"""LLM prerequisite parser: structured JSON output validated against a pydantic schema.

Providers (chosen by env, nothing is hard-coded to a vendor):
  LLM_PROVIDER=anthropic   needs ANTHROPIC_API_KEY, LLM_MODEL (default below)
  LLM_PROVIDER=openai      any OpenAI-compatible server, e.g. local Ollama:
                           LLM_BASE_URL=http://localhost:11434/v1  LLM_MODEL=llama3.1:8b
Responses are cached on disk keyed by (provider, model, prompt version, text) so evaluation
reruns are reproducible and free. Output is validated twice: JSON schema, then every course id
must have a subject code that exists in the catalog; one corrective retry is attempted."""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Annotated, Literal, Union

import pandas as pd
import requests
from pydantic import BaseModel, Field, ValidationError

from .. import config as C
from ..ids import squash
from .rules import ParseResult, clean_text
from .tree import Node, normalize

PROMPT_VERSION = "v1"


class CourseLeaf(BaseModel):
    kind: Literal["course"]
    course: str = Field(description="canonical id: SUBJECT_CODE NUMBER, e.g. 'CMPSC 130A'")
    min_grade: str | None = None
    concurrent: bool = False
    or_equivalent: bool = False


class OtherLeaf(BaseModel):
    kind: Literal["other"]
    text: str


class Group(BaseModel):
    kind: Literal["group"]
    op: Literal["AND", "OR"]
    args: list["Anyn"] = Field(min_length=1)


Anyn = Annotated[Union[CourseLeaf, OtherLeaf, Group], Field(discriminator="kind")]
Group.model_rebuild()


class Output(BaseModel):
    tree: Anyn | None


SYSTEM = """You convert UCSB course prerequisite text into a logic tree. Output ONLY JSON:
{"tree": NODE or null}
NODE is one of:
 {"kind":"group","op":"AND"|"OR","args":[NODE,...]}
 {"kind":"course","course":"SUBJ NUM","min_grade":"C"|null,"concurrent":false,"or_equivalent":false}
 {"kind":"other","text":"..."}   (standing, consent of instructor, major restrictions, placement: anything that is not a course)
Rules:
- ';' separates requirements that must ALL hold (AND). 'or' groups alternatives (OR). 'or' binds tighter than 'and' inside one clause.
  A clause that starts with 'or' after ';' is an alternative to the previous clause.
- Use the catalog subject code (e.g. 'Computer Science 130A' -> 'CMPSC 130A', 'Math 4B' -> 'MATH 4B'). A bare number inherits the previous subject ('Earth 114 and 115').
- min_grade from 'with a grade of C or better' / 'minimum grade of C-' applies to the courses in that clause.
- concurrent=true if the clause says it may be taken concurrently, or 'concurrent enrollment in X'.
- or_equivalent=true for 'or equivalent'. Drop sentences about credit limits ('Not open for credit...').
- Never invent courses. Empty/none -> {"tree": null}.
Example: "CMPSC 40 or MATH 8 with a grade of C or better; PSTAT 120A (may be taken concurrently); open to CS majors only."
-> {"tree":{"kind":"group","op":"AND","args":[
 {"kind":"group","op":"OR","args":[{"kind":"course","course":"CMPSC 40","min_grade":"C","concurrent":false,"or_equivalent":false},{"kind":"course","course":"MATH 8","min_grade":"C","concurrent":false,"or_equivalent":false}]},
 {"kind":"course","course":"PSTAT 120A","min_grade":null,"concurrent":true,"or_equivalent":false},
 {"kind":"other","text":"open to CS majors only"}]}}"""


def to_tree(n) -> Node:
    if n.kind == "course":
        return {"course": squash(n.course), "min_grade": n.min_grade, "concurrent": n.concurrent,
                "or_equivalent": n.or_equivalent}
    if n.kind == "other":
        return {"other": n.text}
    return {"op": n.op, "args": [to_tree(a) for a in n.args]}


def _subject_hint(subjects: pd.DataFrame) -> str:
    return "Subject codes: " + "; ".join(f"{c}={n}" for c, n in zip(subjects.subject_code, subjects.name) if isinstance(n, str))


class LLMParser:
    name = "llm"

    def __init__(self, subjects: pd.DataFrame, transport=None):
        self.provider = os.environ.get("LLM_PROVIDER", "anthropic")
        self.model = os.environ.get("LLM_MODEL", "claude-haiku-5-5" if self.provider == "anthropic" else "llama3.1:8b")
        self.codes = set(subjects.subject_code)
        self.hint = _subject_hint(subjects)
        self.transport = transport or self._http  # injectable for tests (no network)
        self.cache = C.RAW / "llm"
        self.cache.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def available() -> bool:
        p = os.environ.get("LLM_PROVIDER", "anthropic")
        return bool(os.environ.get("ANTHROPIC_API_KEY")) if p == "anthropic" else bool(os.environ.get("LLM_BASE_URL"))

    def _http(self, system: str, user: str) -> str:
        if self.provider == "anthropic":
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                json={"model": self.model, "max_tokens": 1500, "temperature": 0, "system": system,
                      "messages": [{"role": "user", "content": user}]})
            r.raise_for_status()
            return r.json()["content"][0]["text"]
        r = requests.post(os.environ["LLM_BASE_URL"].rstrip("/") + "/chat/completions", timeout=300, json={
            "model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def _validate(self, raw: str) -> Node | None:
        m = re.search(r"\{.*\}", raw, re.S)
        out = Output.model_validate_json(m.group(0) if m else raw)
        tree = to_tree(out.tree) if out.tree else None
        bad = [c for c in _courses(tree) if c.rsplit(" ", 1)[0] not in self.codes]
        if bad:
            raise ValueError(f"unknown subject code in {bad[:3]}")
        return tree

    def parse(self, text: str) -> ParseResult:
        t = clean_text(text)
        if not t:
            return ParseResult(None, [], t)
        key = hashlib.sha256(json.dumps([self.provider, self.model, PROMPT_VERSION, t]).encode()).hexdigest()[:24]
        f = self.cache / f"{key}.json"
        if f.exists():
            d = json.loads(f.read_text())
            return ParseResult(d["tree"], d["flags"], t)
        system = SYSTEM + "\n" + self.hint
        user, tree, flags = f"Prerequisite text: {t}", None, []
        for attempt in range(2):
            try:
                raw = self.transport(system, user)
                tree = normalize(self._validate(raw), keep_text=True, sort=False)
                flags = []
                break
            except (ValidationError, ValueError, KeyError, requests.RequestException) as e:
                flags = ["llm_invalid_output"]
                user = f"Prerequisite text: {t}\nYour previous output was invalid ({str(e)[:200]}). Return valid JSON only."
        f.write_text(json.dumps({"tree": tree, "flags": flags}))
        return ParseResult(tree, flags, t)


def _courses(n) -> list[str]:
    if n is None:
        return []
    if "op" in n:
        return [c for a in n["args"] for c in _courses(a)]
    return [n["course"]] if "course" in n else []


class HybridParser:
    """Rules first; the LLM only sees strings where the rule parser raised an uncertainty flag."""
    name = "hybrid"

    def __init__(self, rules, llm: LLMParser):
        self.rules, self.llm = rules, llm
        self.llm_calls = 0

    def parse(self, text: str) -> ParseResult:
        r = self.rules.parse(text)
        if not r.flags:
            return r
        self.llm_calls += 1
        l = self.llm.parse(text)
        return l if not l.flags and l.tree is not None else r

"""LLM parser plumbing with a mocked transport: validation, retry, caching, hybrid routing. No network."""
import json

from unitree import config as C
from unitree.prereq.llm import HybridParser, LLMParser

GOOD = json.dumps({"tree": {"kind": "group", "op": "AND", "args": [
    {"kind": "course", "course": "CMPSC 16", "min_grade": "C", "concurrent": False, "or_equivalent": False},
    {"kind": "other", "text": "consent of instructor"}]}})


def make(subjects, outputs, tmp_path, monkeypatch):
    monkeypatch.setattr(C, "RAW", tmp_path)
    calls = []
    def transport(system, user):
        calls.append(user)
        return outputs[min(len(calls) - 1, len(outputs) - 1)]
    return LLMParser(subjects, transport=transport), calls


def test_valid_output_is_converted_and_cached(subjects, tmp_path, monkeypatch):
    p, calls = make(subjects, [GOOD], tmp_path, monkeypatch)
    r = p.parse("CMPSC 16 with a grade of C or better; consent of instructor")
    assert r.tree["op"] == "AND" and r.tree["args"][0]["course"] == "CMPSC 16" and not r.flags
    p.parse("CMPSC 16 with a grade of C or better; consent of instructor")
    assert len(calls) == 1  # second call served from the disk cache


def test_invalid_json_triggers_one_retry(subjects, tmp_path, monkeypatch):
    p, calls = make(subjects, ["not json", GOOD], tmp_path, monkeypatch)
    r = p.parse("CMPSC 16; consent")
    assert len(calls) == 2 and r.tree is not None and not r.flags


def test_unknown_subject_is_rejected(subjects, tmp_path, monkeypatch):
    bad = json.dumps({"tree": {"kind": "course", "course": "ZZZZ 1", "min_grade": None, "concurrent": False, "or_equivalent": False}})
    p, calls = make(subjects, [bad, bad], tmp_path, monkeypatch)
    r = p.parse("ZZZZ 1")
    assert r.tree is None and r.flags == ["llm_invalid_output"]


def test_hybrid_only_calls_llm_when_rules_flag(subjects, rules, tmp_path, monkeypatch):
    p, calls = make(subjects, [GOOD], tmp_path, monkeypatch)
    h = HybridParser(rules, p)
    h.parse("CMPSC 16")                      # clean rule parse -> no LLM
    assert h.llm_calls == 0
    h.parse("Zorp 12 or Mathematics 4A")     # unresolved subject -> flagged -> LLM
    assert h.llm_calls == 1

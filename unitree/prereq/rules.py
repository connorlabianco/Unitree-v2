"""Rule-based prerequisite parser -> AND/OR tree.

Grammar (informal), applied in this order:
  text      := sentence*                 sentences that are not prerequisites (credit limits) are dropped
  sentence  := clause (';' clause)*      clauses are joined by AND, unless a clause starts with 'or'
  clause    := item (conn item)*         'or' binds tighter than 'and'; commas take the next explicit
                                         connector in the list ('A, B, or C' -> OR; 'A, B, and C' -> AND).
                                         An 'or consent/approval of instructor' alternative waives the WHOLE
                                         clause or sentence: 'A and B or consent' -> OR(AND(A, B), consent).
  item      := course | other            course = SUBJECT NUMBER | NUMBER (inherits previous subject)
Clause-level modifiers are removed before splitting and applied to every course in the clause:
  'with a (minimum) grade of C- (or better)'  -> min_grade
  '(may be taken concurrently ...)' / 'concurrent enrollment in X' -> concurrent
  'or equivalent'                              -> or_equivalent
Anything that is not a course (standing, consent, major restrictions, placement...) is an OTHER leaf.

This replaces v1, whose regex flattened ';'-separated AND requirements into OR chains.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

import pandas as pd

from .. import config as C
from ..ids import make_id
from .tree import Node, course, make_group, normalize, other

NUMTOK = re.compile(r"^(\d{1,3})(?!(?:st|nd|rd|th)\b)([A-Za-z]{0,3})((?:-[A-Za-z]{1,3})*)$", re.I)  # '2nd year' is not course 2ND
NUMTOK_LAB = re.compile(r"^\d{1,3}[A-Za-z]{0,2}-\d?[A-Za-z]{1,3}$")
FILLER = {"and", "or", "a", "the", "of", "in", "with", "one", "course", "courses", "from", "any",
          "completion", "completed", "either", "both", "to", "taken", "concurrent", "concurrently",
          "enrollment", "registration", "pre-requisites", "prerequisites", "prerequisite"}
OTHER_KEYS = ("standing", "consent", "approval", "permission", "major", "majors", "admission",
              "placement", "honors", "appointment", "enrollment", "instructor", "department",
              "status", "level", "program", "credential", "student", "students")
DROP_SENTENCE = re.compile(
    r"^(?:note\b|part of (?:a|the)\b|not open for credit|may not be taken|may be repeated|cannot be taken|no credit|"
    r"students? (?:who|may not|cannot)|this course|credit (?:is|will)|only (?:one|\d)|"
    r"lab fee|enrollment (?:is )?(?:limited|restricted)|same as|cross-?listed)", re.I)
CMARK, GMARK = "\u2062c\u2062", "\u2063"
ACCEPT_CONC = re.compile(r"^concurrent\s+(?:enrollment|registration|attendance)\s+(?:is\s+)?(?:accepted|allowed|permitted|ok)$", re.I)
ALL_PREREQS = re.compile(r"\b(?:all|each|every)\s+(?:of\s+(?:the\s+)?)?(?:listed\s+|above\s+|these\s+)?(?:pre-?requisites?|courses)\b", re.I)
ENROLLED_LEAD = re.compile(r"^\s*(?:must\s+be\s+|be\s+)?(?:currently\s+)?enrolled\s+in\s+", re.I)
SLASH_NUM = re.compile(r"(\b\d{1,3}[A-Za-z]{0,3})\s*/\s*(\d{1,3}[A-Za-z]{0,3}\b)")

# Exclusion / credit-limitation wording ('Not open to students who have completed X', 'Not open for credit to ...',
# 'may not be taken for major credit', 'Cannot be taken concurrently with Y'): these say what is NOT allowed,
# so their course numbers are never prerequisites. Matched anywhere in a sentence or ';'-clause.
CREDIT_LIMIT = re.compile(
    r"\bnot\s+open\s+(?:for\s+(?:major\s+)?credit\b|to\s+(?:students|those|anyone)\s+(?:who|with)\b)"
    r"|\b(?:no|without)\s+(?:unit\s+|additional\s+|duplicate\s+)?credit\b"
    r"|\b(?:may|can|will|could)\s*not\s+(?:be\s+(?:taken|applied|used|counted|repeated|received|earned)|receive|earn|count|enroll)\b"
    r"|\bcannot\s+(?:be\s+(?:taken|used|applied|counted|repeated|received|earned)|receive|earn|count|enroll)\b"
    r"|\bstudents?\s+who\s+(?:have\s+)?(?:received|earned|completed|taken|passed)\b[^.;]*\b(?:credit|may\s*not|cannot|will\s+not|not\s+(?:be\s+)?(?:allowed|eligible|permitted))\b"
    r"|\bcredit\s+(?:is|will\s+be|can\s+be)\s+(?:not|given|allowed|awarded|lost)\b"
    r"|\bmay\s+be\s+repeated\b|\bduplicat\w*\s+credit\b", re.I)
GRADE = re.compile(
    r"(?:\bwith\s+)?(?:\ban?\s+)?(?:\bminimum\s+)?\b(?:grades?|score)\b(?:\s+of)?\s+(?:an?\s+(?=[A-F][+-]?(?![A-Za-z0-9])))?(?:no\s+lower\s+than\s+)?"
    r"(?P<g>[A-F][+-]?)(?![A-Za-z0-9])(?:\s+or\s+(?:better|above|higher))?(?:\s+in\s+(?:each|all)(?:\s+courses?)?)?",
    re.I)
GRADE3 = re.compile(r"\b(?:an?\s+)(?P<g>[A-D][+-]?)(?:\s+or\s+(?:better|higher|above))?\s+in\b(?=\s+[A-Za-z0-9])", re.I)
GRADE2 = re.compile(r"\b(?P<g>[A-D][+-]?)\s+or\s+(?:better|above|higher)(?![A-Za-z0-9])(?:\s+in\s+(?:each|all)(?:\s+courses?)?)?", re.I)
EQUIV = re.compile(r"\bor\s+(?:the\s+)?(?:its\s+)?equivalents?(?:\s+(?:preparation|course|courses|background|experience|course\s*work|coursework))?\b", re.I)
PASS_OR = re.compile(r"(?:\bwith\s+)?(?:\ba\s+)?\bgrade\s+of\s+[PS]\s+or\s+(?=(?:a\s+)?grade)", re.I)
TRAIL_CONC = re.compile(r"\b(?:to\s+be\s+|must\s+be\s+)?taken\s+(?:concurrently|in\s+conjunction\s+with)\b|\bin\s+conjunction\s+with\b", re.I)
WAIVER_KEYS = re.compile(r"consent|approval|permission", re.I)
ONE_OF = re.compile(r"\b(?:one|any|1)\s+(?:course\s+)?(?:from|of)\b", re.I)
CONC_LEAD = re.compile(r"^\s*(?:requires\s+)?concurrent\s+(?:enrollment|registration)\s*,?\s*(?:(?:in|with)\s+|or\s+)", re.I)
MANUAL_ALIAS = {"creative studies-computer science": "CMPTGCS", "creative studies computer science": "CMPTGCS",
                "writing and literature cs": "W&L CS", "w and l cs": "W&L CS", "cs": "CMPSC", "comp sci": "CMPSC", "psychology": "PSY", "stats": "PSTAT",
                "statistics": "PSTAT", "math": "MATH", "mathematics": "MATH"}


class SubjectResolver:
    """Resolve 'Computer Science', 'CMPSC', 'Chem', 'Math' ... to a subject code, using the catalog's
    own subject names/codes (no hand-maintained department list; a tiny alias table for a few
    colloquial forms). Order: exact code -> exact name -> alias -> unique name prefix."""

    def __init__(self, subjects: pd.DataFrame):
        self.codes = {c.lower().replace(" ", ""): c for c in subjects.subject_code}
        self.known, self.n_courses = set(), {}
        cat = C.STAGED / "catalog_courses.parquet"
        if cat.exists():  # used only to break ties between subject codes that share a name
            ids = pd.read_parquet(cat, columns=["course_id", "subject_code"])
            self.known = set(ids.course_id)
            self.n_courses = ids.subject_code.value_counts().to_dict()
        self.code_words = {c.lower(): c for c in subjects.subject_code}
        by_name: dict[str, list[str]] = {}
        for c, n in zip(subjects.subject_code, subjects.name):
            if isinstance(n, str) and n.strip():
                by_name.setdefault(self._norm(n), []).append(c)
        # several codes per name (e.g. 'ANTH', 'ANTH W'): prefer the shortest = the base subject
        # ... but a code that abbreviates the name ('RG ST' for 'Religious Studies') beats a code of another language/unit
        # that merely belongs to the same department (ARB, HEB, PER are also filed under 'Religious Studies')
        self.cands = {}
        for n, cs in by_name.items():
            ab = [c for c in cs if self._abbrev(c, n)]
            self.cands[n] = sorted(ab or cs, key=lambda x: (-self.n_courses.get(x, 0), len(x), x))
        self.names = {n: cs[0] for n, cs in self.cands.items()}
        and_names: set[str] = set()
        for n in by_name:  # 'speech and hearing sciences' -> also protect 'speech and hearing' (people drop the tail)
            ws = n.split()
            for i, w in enumerate(ws):
                if w == "and" and 0 < i < len(ws) - 1:
                    and_names.update(" ".join(ws[:j]) for j in range(i + 2, len(ws) + 1))
        and_names = sorted(and_names, key=len, reverse=True)
        self.protect = re.compile(r"\b(" + "|".join(re.escape(n).replace(r"\ and\ ", r"\s+and\s+") for n in and_names) + r")\b", re.I) if and_names else None

    def shield(self, text: str) -> str:
        """Hide the 'and' inside subject names ('Speech and Hearing Sciences') from the connector splitter."""
        return self.protect.sub(lambda m: re.sub(r"\s+and\s+", " ∧ ", m.group(1), flags=re.I), text) if self.protect else text

    @staticmethod
    def _norm(s: str) -> str:
        s = re.sub(r"(?<=[a-z])/(?=[a-z])", " ", s.lower())  # 'Chicana/o Studies'
        return re.sub(r"\s+", " ", s.replace("&", "and").replace("∧", "and").replace(".", "")).strip()

    @staticmethod
    def _subseq(code: str, word: str) -> bool:
        it = iter(word)
        return all(ch in it for ch in code)

    @classmethod
    def _abbrev(cls, code: str, name: str) -> bool:
        k, w = re.sub(r"[^a-z]", "", code.lower()), re.sub(r"[^a-z]", "", name.lower())
        return len(k) >= 2 and k[0] == w[:1] and cls._subseq(k, w)

    def _fuzzy_code(self, p: str) -> str | None:
        """'arabic' -> ARB, 'marine cs' -> MARINCS, 'art history' -> ARTHI: the code's letters occur in order in the
        phrase, share its first two letters and make up at least half of it; accepted only if exactly one code fits."""
        words = p.split()
        w = re.sub(r"[^a-z]", "", p)
        if len(w) < 5 or re.search(r"\d", p) or any(x in FILLER or x in ("into", "years", "year") for x in words):
            return None

        def uses_last_word(k: str) -> bool:  # 'art history' -> ARTHI must draw on 'history', not just on 'art'
            if len(words) < 2:
                return True
            return not self._subseq(k, re.sub(r"[^a-z]", "", "".join(words[:-1])))
        hits = {c for k, c in self.codes.items()
                if len(k) >= 3 and k.isalpha() and k[:2] == w[:2] and 2 * len(k) >= len(w) and self._subseq(k, w) and uses_last_word(k)
                and not (k.endswith('w') and k[:-1] in self.codes)}  # never guess the online ('W') variant of a subject
        if len(hits) > 1:  # prefer the code that agrees with the longest prefix of the phrase ('arthi' over 'artst')
            def pre(c: str) -> int:
                k = c.lower().replace(" ", "")
                return next((i for i, (a, b) in enumerate(zip(k, w)) if a != b), min(len(k), len(w)))
            best = sorted(hits, key=lambda c: -pre(c))
            hits = {best[0]} if pre(best[0]) > pre(best[1]) else hits
        return hits.pop() if len(hits) == 1 else None

    def resolve(self, words: list[str], num: str | None = None) -> str | None:
        """num (the course number that follows) breaks ties between codes sharing a name: prefer the code
        under which that course exists in the catalog, else the code with the most courses."""
        p = self._norm(" ".join(words))
        if not p:
            return None
        if p.endswith(" cs") and len(p) > 5:  # 'Physics CS' -> PHYS CS
            base = self.resolve(words[:-1] if len(words) > 1 else [p[:-3]], num)
            if base and (base + " cs").replace(" ", "").lower() in self.codes:
                return self.codes[(base + " cs").replace(" ", "").lower()]
        if p.replace(" ", "") in self.codes:
            return self.codes[p.replace(" ", "")]
        if p in self.names:
            if num and len(self.cands[p]) > 1:
                hit = next((c for c in self.cands[p] if make_id(c, num) in self.known), None)
                if hit:
                    return hit
            return self.names[p]
        if p in MANUAL_ALIAS and (MANUAL_ALIAS[p] in self.code_words.values()):
            return MANUAL_ALIAS[p]
        if len(p) >= 4 and " " not in p:  # 'italian' -> ITAL, 'korean' -> KOR: unique code-prefix of the word
            hits = {c for k, c in self.codes.items()
                    if len(k) >= 3 and not k.endswith("w") and p.startswith(k[:4]) and (len(k) <= 4 or p[:5] == k[:5])}
            if len(hits) == 1:
                return hits.pop()
        if len(p) >= 3:
            hits = {c for n, c in self.names.items() if n.startswith(p)}
            if len(hits) == 1:
                return hits.pop()
        ws = p.split()
        if len(ws) >= 2:  # 'film studies' ~ 'film and media studies' / 'chicana o studies': words appear in order
            hits = {c for n, c in self.names.items() if _prefix_in_order(ws, n.split())}
            if len(hits) == 1:
                return hits.pop()
        return self._fuzzy_code(p)


def _prefix_in_order(ws: list[str], name_ws: list[str]) -> bool:
    """every phrase word is (a prefix of) a name word, in the name's order; whole words only for the first word."""
    ws2 = [w for w in ws if len(w) > 1]  # 'Chicana/o' = chicana + a one-letter ending
    ws = ws2 if len(ws2) >= 2 else ws  # ('Music A' keeps its 'A')
    it = iter(name_ws)
    return all(any(nw == w or (i > 0 and nw.startswith(w)) for nw in it) for i, w in enumerate(ws))


@dataclass
class ParseResult:
    tree: Node | None
    flags: list[str] = field(default_factory=list)  # uncertainty signals: used by the hybrid router
    cleaned: str = ""


def clean_text(t: str) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", t or ""))
    t = re.sub(r"\bPh\.\s?D\.", "PhD", t)
    t = re.sub(r"\b(e\.g|i\.e|etc|dept|Dr)\.", lambda m: m.group(1), t)
    t = re.sub(r"(?<=[A-Za-z])(\d)", r" \1", re.sub(r"\b([A-Za-z]{2,6})(\d{1,3}[A-Za-z]{0,3})\b", r"\1 \2", t))
    return re.sub(r"\s+", " ", t).strip()


class RuleParser:
    name = "rules"

    def __init__(self, subjects: pd.DataFrame):
        self.res = SubjectResolver(subjects)

    # ---- numbers/series -------------------------------------------------------------------
    def _expand_num(self, tok: str) -> tuple[list[str], bool]:
        lp = re.match(r"^(\d{1,3})([A-Za-z]{0,2})-(?:\1)?([A-Za-z]{1,3})$", tok)  # lab pairs: 1A-AL, 2-2L
        if lp:
            d, l, part = lp.groups()
            if (l and part.upper().startswith(l.upper())) or not l:
                return [d + l, d + part], True
        m = NUMTOK.match(tok)
        if not m:
            return [], False
        digits, letters, rest = m.groups()
        if rest:
            parts = [x for x in rest.split("-") if x]
            if len(letters) == 2 and letters[1].upper() == "A" and letters[0].upper() != "A" and all(len(x) == 1 for x in parts):  # 209LA-B-C
                return [digits + letters] + [digits + letters[0] + x for x in parts], True
            if len(letters) == 2 and all(len(x) == 2 and x[0].upper() == letters[0].upper() for x in parts):  # 276LA-LB-LC
                return [digits + l for l in [letters] + parts], True
            if len(letters) > 1 or (len(parts) == 1 and len(parts[0]) > 1) or any(len(x) > 2 for x in parts):
                return [], False  # 109AA-ZZ is a range, not a series
            return [digits + l for l in [letters] + parts], True  # series 104A-B-C, 6A-AL-B-BL-C-CL
        return [digits + letters], False

    def _item(self, piece: str, inherit: str | None, flags: list[str]) -> tuple[list[Node], str | None, bool]:
        """Parse one connector-delimited piece -> (nodes, subject_to_inherit, is_series)."""
        if re.search(r"(?:>=|≥)\s*\d", piece):  # 'AP 36 >=4', 'IB BL >=6': test scores, not courses
            return [other(piece.strip(" .,:"))], inherit, False
        words = piece.strip(" .,:").split()
        idx = next((i for i, w in enumerate(words) if NUMTOK.match(w.strip(".,:")) or NUMTOK_LAB.match(w.strip(".,:"))), None)
        if idx is None:
            return ([other(piece)] if piece.strip(" .,:") else []), inherit, False
        subj = None
        if idx >= 1 and words[idx - 1].strip(".,:").lower() == "w":
            # 'Spanish w2' / 'Anthropology W 3': the W (online) variant of a subject has its own code, e.g. 'SPAN W'
            base = None
            for k in range(min(4, idx - 1), 0, -1):
                base = self.res.resolve([w.strip(".,:") for w in words[idx - 1 - k:idx - 1]])
                if base:
                    break
            base = base or (inherit if idx == 1 else None)
            wcode = self.res.codes.get(base.lower().replace(" ", "") + "w") if base else None
            if wcode:
                subj = wcode
        for k in range(min(4, idx), 0, -1) if subj is None else ():  # longest resolvable subject run before the number
            subj = self.res.resolve([w.strip(".,:") for w in words[idx - k:idx]], re.sub(r"[^0-9A-Za-z]", "", words[idx]))
            if subj:
                break
        lead = [w.lower().strip(".,:") for w in words[:idx]]
        if subj is None:
            if all(w in FILLER for w in lead) and inherit:
                subj = inherit
            else:
                tail = [w for w in lead if w not in FILLER]
                # an unknown capitalised word right before a number is probably an unknown subject
                if tail and words[idx - 1][:1].isupper() and len(words[idx - 1]) <= 8 and len(tail) <= 2:
                    flags.append(f"unresolved_subject:{words[idx-1]}")
                    subj = words[idx - 1].upper()
                else:
                    return [other(piece)], inherit, False
        nums, series = self._expand_num(words[idx].strip(".,:"))
        if not nums:
            flags.append("range_unparsed")
            return [other(piece)], inherit, False
        if any(NUMTOK.match(w.strip(".,:")) for w in words[idx + 1:]):
            flags.append("multiple_numbers_in_item")
        if re.search(r"\d-\d", words[idx]) and not re.match(r"^(\d+)[A-Za-z]{0,2}-\1[A-Za-z]{1,3}$", words[idx]):
            flags.append("numeric_range")
        return [course(make_id(subj, n)) for n in nums], subj, series

    # ---- clause ---------------------------------------------------------------------------
    def _clause(self, text: str, flags: list[str], inherit: str | None, equiv0: bool = False,
                split: bool = True) -> tuple[Node | None, str | None]:
        text = re.sub(r"^\s*completion\s+of,?\s+or\s+(?=concurrent)", "", text, flags=re.I)  # 'Completion of, or concurrent enrollment, in X'
        equiv_all = equiv0 or bool(EQUIV.search(text))
        if split and equiv_all and not equiv0:
            text = EQUIV.sub(" ", text)  # 'or equivalent' is clause-wide: it must not start a ', or' alternative
        text = SLASH_NUM.sub(r"\1 or \2", text)  # 'Chem 1B/2B'
        if split:  # 'A and B, or C, D, and E, or F': a comma before 'or' separates ALTERNATIVES that may contain 'and'
            segs = [x for x in re.split(r",\s*or\b,?\s*", re.sub(r"\(\s*or\b[^)]*\)", lambda m: m.group(0).replace(",", ";"), text), flags=re.I) if x.strip(" ,")]
            if len(segs) > 1 and any(re.search(r"\band\b", g, re.I) for g in segs):
                nodes, subj = [], inherit
                for g in segs:
                    nd, subj = self._clause(g, flags, subj, equiv_all, split=False)
                    if nd is not None:
                        nodes.append(nd)
                return make_group("OR", nodes), subj
        concurrent = False
        waiver = None
        for m in re.finditer(r"\(\s*or\s+([^)]*)\)", text, re.I):  # '(or Instructor Approval)' / '(or MCDB 151)'
            if WAIVER_KEYS.search(m.group(1)):
                waiver = m.group(1).strip()
        text = re.sub(r"\(\s*or\s+([^)]*(?:consent|approval|permission)[^)]*)\)", " ", text, flags=re.I)
        text = re.sub(r"\(\s*(or\s+[^)]*\d[^)]*)\)", r" \1 ", text, flags=re.I)
        text = re.sub(r"\([^)]*\)", lambda m: f" {CMARK} " if re.search("concurren", m.group(0), re.I) else " ", text)
        text = re.sub(r"\band/or\b", " or ", text, flags=re.I)
        text = PASS_OR.sub(" ", text)
        if TRAIL_CONC.search(text):
            text = TRAIL_CONC.sub(f" {CMARK} ", text)
        equiv = equiv_all
        text = EQUIV.sub(" ", text)
        for rx in (GRADE, GRADE2):  # the grade phrase stays in the text as a marker so its SCOPE can be decided below
            text = rx.sub(lambda m: f" {GMARK}{m.group('g').upper()}{GMARK} ", text)
        m = CONC_LEAD.match(text) or ENROLLED_LEAD.match(text)
        if m:
            concurrent, text = True, text[m.end():]
        one_of = bool(ONE_OF.search(text))
        text = ONE_OF.sub(" ", text)
        text = GRADE3.sub(lambda m: f" {GMARK}{m.group('g').upper()}{GMARK} ", text)
        text = re.sub(rf"[\s,]*({GMARK}[A-F][+-]?{GMARK}|{CMARK})", r" \1", text)  # a marker belongs to the item before it
        text = re.sub(r"\s+", " ", text).strip(" ,.")
        text = self.res.shield(re.sub(r"\s*&\s*", " and ", text))
        if not text:
            return None, inherit
        if not re.search(r"\b\d", re.sub(rf"{GMARK}[A-F][+-]?{GMARK}|{CMARK}", " ", text)):  # no number at all -> pure condition(s)
            text = re.sub(r"\s+", " ", re.sub(rf"{GMARK}[A-F][+-]?{GMARK}|{CMARK}", " ", text)).strip(" ,.")
            parts = [p for p in re.split(r"\s*(?:,|\band\b|\bor\b)\s*", text) if p.strip()]
            if len(parts) > 1 and all(any(k in p.lower() for k in OTHER_KEYS) for p in parts):
                op = "OR" if re.search(r"\bor\b", text) and not re.search(r"\band\b", text) else "AND"
                return make_group(op, [other(p) for p in parts]), inherit
            return other(text), inherit
        text = re.sub(r",\s*(and|or)\b", r" \1", text, flags=re.I)  # 'A, B, or C' -> 'A, B or C'
        # split into items; commas take the next explicit connector
        toks = re.split(r"\s+(and|or)\s+|\s*(,)\s*", text, flags=re.I)
        items, conns = [], []
        for t in toks:
            if t is None or t == "":
                continue
            if t.lower() in ("and", "or", ","):
                conns.append(t)
            else:
                items.append(t)
                conns.append(None)
        # rebuild aligned lists: item_i followed by connector_i
        seq_items, seq_conns, pending = [], [], None
        for t in toks:
            if t is None or t.strip() == "":
                continue
            if t.lower() in ("and", "or", ","):
                t = t.lower()
                pending = t if pending in (None, ",") else pending
            else:
                if seq_items:
                    seq_conns.append(pending)
                seq_items.append(t)
                pending = None
        resolved = []
        for i, c in enumerate(seq_conns):
            if c == ",":
                nxt = next((x for x in seq_conns[i + 1:] if x in ("and", "or")), "and")
                c = nxt
            resolved.append(c or "and")
        mark_g, mark_c, lead = [], [], []
        for k, it in enumerate(seq_items):  # grade / concurrency markers found in each item
            gs = re.findall(rf"{GMARK}([A-F][+-]?){GMARK}", it)
            mark_g.append(gs[0] if gs else None)
            mark_c.append(CMARK in it)
            lead.append(bool(gs) and not re.search(r"\d", re.split(GMARK, it)[0]))
            seq_items[k] = re.sub(rf"{GMARK}[A-F][+-]?{GMARK}|{CMARK}", " ", it).strip()
        nodes_per_item: list[list[Node]] = []
        series_flags: list[bool] = []
        subj = inherit
        for it in seq_items:
            ns, subj, series = self._item(it, subj, flags)
            nodes_per_item.append(ns)
            series_flags.append(series)
        item_nodes = [make_group("OR" if one_of else "AND", ns) if series else (ns[0] if len(ns) == 1 else make_group("AND", ns))
                      for ns, series in zip(nodes_per_item, series_flags)]
        # precedence: split on 'and' first, 'or' binds tighter
        groups: list[list[Node]] = [[item_nodes[0]]] if item_nodes else []
        gidx: list[list[int]] = [[0]] if item_nodes else []
        for k, (conn, node) in enumerate(zip(resolved, item_nodes[1:]), start=1):
            if conn == "or":
                groups[-1].append(node)
                gidx[-1].append(k)
            else:
                groups.append([node])
                gidx.append([k])
        n_items = len(seq_items)
        # SCOPE of 'with a grade of C or better' / '(may be taken concurrently)': a lone modifier that opens or closes the
        # clause covers every course in it ('A and B with a grade of C'); otherwise it covers the 'and'-group it is in.
        g_of = [None] * n_items
        c_of = [concurrent] * n_items
        gm = [i for i in range(n_items) if mark_g[i]]
        cm = [i for i in range(n_items) if mark_c[i]]

        def group_of(i: int) -> list[int]:
            return next(g for g in gidx if i in g)
        for i in gm:
            whole = len(gm) == 1 and ((lead[i] and i == 0) or (not lead[i] and i == n_items - 1))
            for j in (range(n_items) if whole else group_of(i)):
                g_of[j] = g_of[j] or mark_g[i]
        for i in cm:
            whole = len(cm) == 1 and "or" not in resolved
            for j in (range(n_items) if whole else group_of(i)):
                c_of[j] = True
        for k, ns in enumerate(nodes_per_item):
            for n in ns:
                if "course" in n:
                    n["min_grade"], n["concurrent"], n["or_equivalent"] = g_of[k], c_of[k], equiv
        if len(groups) > 1 and "other" in groups[-1][-1] and len(groups[-1]) > 1 and WAIVER_KEYS.search(groups[-1][-1]["other"]):
            waiver_node = groups[-1].pop()  # 'A and B or consent of instructor' -> OR(AND(A, B), consent)
            return make_group("OR", [make_group("AND", [make_group("OR", g) for g in groups]), waiver_node]), subj
        node = make_group("AND", [make_group("OR", g) for g in groups])
        if waiver and node is not None:
            node = make_group("OR", [node, other(waiver)])
        return node, subj

    # ---- top level --------------------------------------------------------------------------
    def parse(self, text: str) -> ParseResult:
        t = clean_text(text)
        t = re.sub(r"^(?:pre-?requisites?(?:\s+courses?)?|prerequisites?)\s*[:\-]\s*", "", t, flags=re.I)
        flags: list[str] = []
        t = re.sub(r"(?<=[a-z]{2}\.)(?=[A-Z])", " ", t)  # 'equivalent.Passing score ...'
        if not t:
            return ParseResult(None, [], t)
        sentences = []
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", t):
            if DROP_SENTENCE.match(s.strip()):
                continue
            # lower-case text has no capital to split on: drop only the exclusion sub-sentence, keep the rest
            sentences += [p for p in re.split(r"(?<=[a-z0-9]\.)\s+(?=[A-Za-z])", s) if not CREDIT_LIMIT.search(p)]
        clauses: list[tuple[str, str]] = []  # (join_with_previous, text)
        for s in sentences:
            for c in s.split(";"):
                c = c.strip(" .")
                if not c or CREDIT_LIMIT.search(c):
                    continue
                m = re.match(r"^(and|or)\b[\s,]*", c, re.I)
                join = "and"
                if m:
                    join, c = m.group(1).lower(), c[m.end():]
                clauses.append((join, c))
        groups: list[Node] = []
        inherit = None
        for join, c in clauses:
            if ACCEPT_CONC.match(c) and groups:  # 'Linguistics 20 and 106; concurrent enrollment accepted.'
                _set_attr(groups[-1], concurrent=True)
                continue
            if ALL_PREREQS.search(c) and not re.search(r"\b\d", re.sub(r"\bC-|\b[A-D][+-]?\b", "", c)) and groups:
                m = GRADE.search(c) or GRADE2.search(c)  # 'Completion of all listed prerequisites with a grade of C- or better'
                if m:
                    for g in groups:
                        _set_attr(g, min_grade=m.group("g").upper())
                    continue
            node, inherit = self._clause(c, flags, inherit)
            if node is None:
                continue
            if join == "or" and groups and "other" in node and WAIVER_KEYS.search(node["other"]):
                groups = [make_group("OR", [make_group("AND", groups), node])]  # consent waives everything before it
            elif join == "or" and groups:
                groups[-1] = make_group("OR", [groups[-1], node])
            else:
                groups.append(node)
        tree = normalize(make_group("AND", groups), keep_text=True, sort=False)
        digits_left = re.search(r"\d", t) and tree is not None and not any("course" in l for l in _leaves(tree))
        if digits_left:
            flags.append("digits_but_no_courses")
        return ParseResult(tree, sorted(set(flags)), t)


def _set_attr(n, **kw):
    """Set course attributes (min_grade / concurrent) on every course leaf below n that has none yet."""
    for leaf in _leaves(n):
        if "course" in leaf:
            for k, v in kw.items():
                if not leaf.get(k):
                    leaf[k] = v


def _leaves(n):
    if n is None:
        return []
    return [l for a in n["args"] for l in _leaves(a)] if "op" in n else [n]

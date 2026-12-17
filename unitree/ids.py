"""Course-ID normalization shared by every source.

Canonical form: ``SUBJ NUM`` (single space, upper case), e.g. ``CMPSC 130A``.
Inputs seen in the wild:
  Coursedog   "CMPSC130A"  (+ subjectCode "CMPSC", courseNumber "130A")
  Daily Nexus "CMPSC   130A" / "CH E     5"  (fixed-width, padded)
  UCSB API    courseId "CMPSC    130A " (padded)
  Prereq text "Computer Science 130A", "CS 130A", "CMPSC 130A"
"""
from __future__ import annotations

import re

_WS = re.compile(r"\s+")
# course number: 1-3 digits, optional letters (130A, 5, 1AL, 596, 24NH), optional trailing letters
NUM = r"\d{1,3}[A-Z]{0,3}(?:-[A-Z]{1,3})?"


def squash(s: str) -> str:
    return _WS.sub(" ", s.strip().upper())


def make_id(subject: str, number: str) -> str:
    return f"{squash(subject)} {squash(number)}"


def split_id(course_id: str) -> tuple[str, str]:
    """'CH E 5' -> ('CH E', '5'): the number is the last token."""
    s = squash(course_id)
    subj, _, num = s.rpartition(" ")
    return subj, num


def normalize_padded(raw: str) -> str:
    """Normalize 'CMPSC   130A', 'CMPSC130A', 'CH E     5' -> canonical."""
    s = squash(raw)
    if " " in s:
        subj, num = split_id(s)
        return make_id(subj, num)
    m = re.match(rf"^([A-Z&]+?)({NUM})$", s)  # glued form: CMPSC130A
    if m:
        return make_id(m.group(1), m.group(2))
    return s


def level_of(number: str) -> int | None:
    m = re.match(r"(\d+)", number)
    return int(m.group(1)) if m else None


def level_band(number: str) -> str:
    n = level_of(number)
    if n is None:
        return "unknown"
    return "lower" if n < 100 else "upper" if n < 200 else "grad"


# Quarter helpers. UCSB codes: YYYYQ where Q: 1 Winter, 2 Spring, 3 Summer, 4 Fall.
QNAME = {1: "Winter", 2: "Spring", 3: "Summer", 4: "Fall"}
QNUM = {v: k for k, v in QNAME.items()}


def quarter_code(year: int, quarter: str | int) -> str:
    q = QNUM[quarter] if isinstance(quarter, str) else int(quarter)
    return f"{int(year)}{q}"


def quarter_index(code: str) -> int:
    """Chronological integer: consecutive quarters differ by 1 within the 4-per-year cycle."""
    return int(code[:4]) * 4 + (int(code[4]) - 1)


def index_to_code(idx: int) -> str:
    return f"{idx // 4}{idx % 4 + 1}"

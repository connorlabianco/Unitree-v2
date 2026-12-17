"""Rule-parser scope: exclusions, subject aliases, 'or equivalent', grade scope and separators."""
import pandas as pd
import pytest

from unitree.prereq.rules import RuleParser
from unitree.prereq.tree import course_ids, pair_relations

SUBJ = pd.DataFrame([
    ("ARB", "Religious Studies"), ("RG ST", "Religious Studies"), ("HEB", "Religious Studies"),
    ("SHS", "Speech & Hearing Sciences"), ("SPCH", "Speech & Hearing Sciences"),
    ("FAMST", "Film and Media Studies"), ("CH ST", "Chicana and Chicano Studies"), ("MARINCS", "Creative Studies"),
    ("ARTHI", "History of Art & Architecture"), ("POL S", "Political Science"), ("PSTAT", "Statistics and Applied Probability"),
    ("MATH", "Mathematics"), ("PHYS", "Physics"), ("CHEM", "Chemistry"), ("ME", "Mechanical Engineering"), ("ECE", "Electrical and Computer Engineering"),
    ("ECON", "Economics"), ("MUS", "Music"), ("MAT", "Materials"), ("PSY", "Psychological and Brain Sciences"), ("ENGL", "English"), ("WRIT", "Writing"),
], columns=["subject_code", "name"])


@pytest.fixture(scope="module")
def rp():
    return RuleParser(SUBJ)


def t(rp, s):
    return rp.parse(s).tree


def attrs(tree):
    def walk(n):
        if "op" in n:
            for a in n["args"]:
                yield from walk(a)
        elif "course" in n:
            yield n
    return {n["course"]: n for n in walk(tree)}


# credit-limitation / exclusion sentences are not prerequisites
@pytest.mark.parametrize("s", [
    "NOT OPEN TO STUDENTS WHO HAVE RECEIVED CREDIT FOR POLITICAL SCIENCE 5, 10, 12.",
    "Not open for credit to students who have completed more advanced work in German 5.",
    "Not open to students who have completed Math 8.",
])
def test_exclusion_sentences_are_dropped(rp, s):
    assert t(rp, s) is None


def test_exclusion_sentence_after_real_prereq_is_dropped(rp):
    tree = t(rp, "Mathematics 3C with a grade of B or better. Not open to students who have completed Math 8. Cannot be taken concurrently with Chemistry 1A.")
    assert course_ids(tree) == {"MATH 3C"}


# subject names that are not catalog department names
def test_subject_names_resolve_to_catalog_codes(rp):
    assert t(rp, "Arabic 148B.")["course"] == "ARB 148B"
    assert t(rp, "Marine CS 100A")["course"] == "MARINCS 100A"
    assert t(rp, "Chicana/o Studies 1A.")["course"] == "CH ST 1A"
    assert t(rp, "Art History 6K")["course"] == "ARTHI 6K"


def test_and_inside_a_shortened_subject_name(rp):
    tree = t(rp, "Psychology 1 and Speech and Hearing 50.")
    assert course_ids(tree) == {"PSY 1", "SHS 50"}
    assert t(rp, "Film and Media 96 with a grade of C or better.") == {"course": "FAMST 96", "min_grade": "C", "concurrent": False, "or_equivalent": False}


def test_same_name_codes_prefer_the_abbreviating_code(rp):
    assert t(rp, "Religious Studies 10E")["course"] == "RG ST 10E"


# 'or equivalent(s)' applies to the whole conjunction
def test_or_equivalents_covers_every_course(rp):
    a = attrs(t(rp, "PSTAT 207A-B and 220A or equivalents."))
    assert set(a) == {"PSTAT 207A", "PSTAT 207B", "PSTAT 220A"} and all(n["or_equivalent"] for n in a.values())


# grade scope
def test_grade_covers_all_courses_when_it_closes_the_clause(rp):
    a = attrs(t(rp, "Upper Division standing and Writing 2 and Writing 50, with grades of B- or better."))
    assert a["WRIT 2"]["min_grade"] == "B-" and a["WRIT 50"]["min_grade"] == "B-"
    a = attrs(t(rp, "PSTAT 120A-B and PSTAT 126 with a minimum grade of C or better."))
    assert all(n["min_grade"] == "C" for n in a.values())


def test_grade_stays_local_when_other_courses_follow(rp):
    a = attrs(t(rp, "Physics 7A or Physics 2, and ME 14 with a minimum grade of C-, and Math 6B or Math 5C (may be taken concurrently)."))
    assert a["ME 14"]["min_grade"] == "C-" and a["PHYS 7A"]["min_grade"] is None
    assert a["MATH 6B"]["concurrent"] and a["MATH 5C"]["concurrent"] and not a["ME 14"]["concurrent"]


def test_two_grade_phrases_are_scoped_separately(rp):
    a = attrs(t(rp, "Chemistry 1A with a grade of C or better and Math 4A with a grade of B or better"))
    assert a["CHEM 1A"]["min_grade"] == "C" and a["MATH 4A"]["min_grade"] == "B"


def test_grade_for_all_listed_prerequisites_sentence(rp):
    a = attrs(t(rp, "MATH 3A, and PHYS 6A; Completion of all listed prerequisites with a grade of C- or better."))
    assert set(a) == {"MATH 3A", "PHYS 6A"} and all(n["min_grade"] == "C-" for n in a.values())


def test_a_grade_in_a_course(rp):
    a = attrs(t(rp, "Proficiency in programming, and a C- in ECE 152A."))
    assert a["ECE 152A"]["min_grade"] == "C-"


# ', or' separates alternatives that themselves contain 'and'
def test_comma_or_splits_alternatives(rp):
    tree = t(rp, "Mathematics 4A and 4B; and Phys 7A and 7B, or Physics 1, 2, and 3 (may be taken concurrently), or Physics 6A-B-C.")
    assert pair_relations(tree)[frozenset(("PHYS 7A", "PHYS 7B"))] == "AND"
    assert pair_relations(tree)[frozenset(("PHYS 7A", "PHYS 1"))] == "OR"
    assert pair_relations(tree)[frozenset(("PHYS 1", "PHYS 2"))] == "AND"
    assert pair_relations(tree)[frozenset(("MATH 4A", "PHYS 7A"))] == "AND"
    a = attrs(tree)
    assert a["PHYS 1"]["concurrent"] and a["PHYS 3"]["concurrent"] and not a["PHYS 7A"]["concurrent"]
    assert pair_relations(t(rp, "Chemistry 1A and 1B, or Physics 7A and 7B"))[frozenset(("CHEM 1A", "PHYS 7A"))] == "OR"


def test_series_with_lab_suffixes_and_ordinals(rp):
    assert course_ids(t(rp, "Music 209LA-B-C")) == {"MUS 209LA", "MUS 209LB", "MUS 209LC"}
    assert course_ids(t(rp, "Materials 276LA-LB-LC.")) == {"MAT 276LA", "MAT 276LB", "MAT 276LC"}
    assert course_ids(t(rp, "Physics 6A-AL-B-BL")) == {"PHYS 6A", "PHYS 6AL", "PHYS 6B", "PHYS 6BL"}
    assert course_ids(t(rp, "Writing 109AA-ZZ")) == set()  # a range, still not expanded
    assert "ECON 2ND" not in course_ids(t(rp, "2nd year in Economics PhD student standing"))


def test_slash_numbers_and_enrolment_wording(rp):
    tree = t(rp, "Chem 1B/2B, Math 6B")
    assert pair_relations(tree)[frozenset(("CHEM 1B", "CHEM 2B"))] == "OR"
    assert attrs(t(rp, "Completion of, or concurrent enrollment, in Math 3A, Math 3B."))["MATH 3B"]["concurrent"]
    assert attrs(t(rp, "Must be enrolled in Math 3A"))["MATH 3A"]["concurrent"]
    assert attrs(t(rp, "Math 3A and Math 3B; concurrent enrollment accepted."))["MATH 3B"]["concurrent"]

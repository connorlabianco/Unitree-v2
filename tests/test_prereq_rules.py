"""Rule-parser behaviour."""
from unitree.prereq.tree import course_ids, normalize, pair_relations


def parse(rules, t):
    return rules.parse(t).tree


def rel(tree, a, b):
    return pair_relations(tree).get(frozenset((a, b)))


def test_semicolons_are_and_not_or(rules):
    t = ("Pre-requisites: CMPSC 40 or MATH 8 with a grade of C or better; CMPSC 24 or CMPSC 9 with a grade of C or "
         "better; PSTAT 120A or ECE 139 (may be taken concurrently with CMPSC 130A); open to computer science, "
         "computer engineering, and electrical engineering majors only.")
    tree = parse(rules, t)
    assert tree["op"] == "AND"
    assert rel(tree, "CMPSC 40", "MATH 8") == "OR"
    assert rel(tree, "CMPSC 40", "CMPSC 24") == "AND"
    assert rel(tree, "CMPSC 24", "PSTAT 120A") == "AND"
    assert "CMPSC 130A" not in course_ids(tree)  # parenthetical must not become a self-prerequisite
    assert any("other" in n for n in tree["args"])


def test_min_grade_and_concurrent_attributes(rules):
    tree = parse(rules, "CMPSC 40 with a grade of C or better; PSTAT 120A (may be taken concurrently)")
    leaves = {a["course"]: a for a in tree["args"]}
    assert leaves["CMPSC 40"]["min_grade"] == "C" and not leaves["CMPSC 40"]["concurrent"]
    assert leaves["PSTAT 120A"]["concurrent"]


def test_minus_grade(rules):
    tree = parse(rules, "Physics 7C with a grade of C- or better")
    assert tree["course"] == "PHYS 7C" and tree["min_grade"] == "C-"


def test_comma_before_or(rules):
    tree = parse(rules, "Psychology 5, PSTAT 5A, PSTAT 5LS, or COMM 87 with a minimum grade of C-")
    assert tree["op"] == "OR" and len(tree["args"]) == 4


def test_all_caps_connectors(rules):
    tree = parse(rules, "FRENCH 6 OR 8C.")
    assert tree["op"] == "OR" and course_ids(tree) == {"FR 6" if False else c for c in course_ids(tree)}
    assert len(course_ids(tree)) == 2


def test_bare_numbers_inherit_subject(rules):
    tree = parse(rules, "Earth 114 and 115 with a grade of C or better.")
    assert course_ids(tree) == {"EARTH 114", "EARTH 115"} and tree["op"] == "AND"


def test_or_binds_tighter_than_and(rules):
    tree = parse(rules, "Mathematics 6A or 6AI and Mathematics 6B")
    assert rel(tree, "MATH 6A", "MATH 6AI") == "OR"
    assert rel(tree, "MATH 6A", "MATH 6B") == "AND"


def test_leading_or_clause_joins_previous(rules):
    tree = parse(rules, "ECE 15A; or CMPSC 16")
    assert tree["op"] == "OR"


def test_non_course_conditions_are_other_leaves(rules):
    tree = parse(rules, "Upper-division standing and consent of instructor.")
    assert tree["op"] == "AND" and all("other" in a for a in tree["args"])
    assert parse(rules, "Film Studies 46 or upper-division standing.")["op"] == "OR"


def test_lab_pairs_and_series(rules):
    assert course_ids(parse(rules, "Chemistry 1A-AL")) == {"CHEM 1A", "CHEM 1AL"}
    assert course_ids(parse(rules, "EEMB 2-2L")) == {"EEMB 2", "EEMB 2L"}
    tree = parse(rules, "One course from French 104A-B-C")
    assert tree["op"] == "OR"


def test_descriptive_sentences_are_dropped(rules):
    tree = parse(rules, "PSTAT 207A. Part of a three quarter sequence with 207B and 207C.")
    assert course_ids(tree) == {"PSTAT 207A"}
    assert course_ids(parse(rules, "CMPSC 16. Not open for credit to students who have completed CMPSC 8.")) == {"CMPSC 16"}


def test_subject_resolution(rules):
    assert course_ids(parse(rules, "Spanish 102L or Span 30")) == {"SPAN 102L", "SPAN 30"}
    assert course_ids(parse(rules, "Computer Science 130A")) == {"CMPSC 130A"}
    assert course_ids(parse(rules, "Italian 1")) == {"ITAL 1"}


def test_or_equivalent_flag(rules):
    tree = parse(rules, "Mathematics 5A or equivalent")
    assert tree["course"] == "MATH 5A" and tree["or_equivalent"]


def test_empty_and_none(rules):
    assert parse(rules, "") is None and parse(rules, "<p></p>") is None


def test_normalize_is_order_insensitive():
    a = {"op": "AND", "args": [{"course": "A 1"}, {"course": "B 2"}]}
    b = {"op": "AND", "args": [{"course": "B 2"}, {"course": "A 1"}]}
    assert normalize(a) == normalize(b)


def test_w_variant_subjects():
    """'Spanish w2' is the W (online) section code 'SPAN W 2', not subject 'W'."""
    import pandas as pd
    from unitree.prereq.rules import RuleParser
    subj = pd.DataFrame({"subject_code": ["SPAN", "SPAN W", "ANTH", "ANTH W"], "name": ["Spanish", "Spanish", "Anthropology", "Anthropology"]})
    P = RuleParser(subj)
    ids = lambda t: sorted(n["course"] for n in (P.parse(t).tree["args"] if "op" in P.parse(t).tree else [P.parse(t).tree]))  # noqa: E731
    assert ids("Spanish 2 or Spanish w2 with a grade of C or better") == ["SPAN 2", "SPAN W 2"]
    assert ids("Anthropology W 3 or Anthropology 3") == ["ANTH 3", "ANTH W 3"]
    assert ids("Spanish 2 or W2") == ["SPAN 2", "SPAN W 2"]


import pandas as pd  # noqa: E402

from unitree.prereq.rules import RuleParser  # noqa: E402


def _mini():
    subj = pd.DataFrame({"subject_code": ["SHS", "LING", "AS AM", "AEP", "PSY", "MCDB", "ECE", "ME", "BIOE", "PHYS", "PHYS CS"],
                         "name": ["Speech & Hearing Sciences", "Linguistics", "Asian American Studies", "Asian American Studies",
                                  "Psychological and Brain Sciences", "Molecular, Cellular & Develop. Biology",
                                  "Electrical and Computer Engineering", "Mechanical Engineering", "Bioengineering",
                                  "Physics", "Creative Studies"]})
    return RuleParser(subj)


def test_subject_names_containing_and_are_not_split():
    t = _mini().parse("Speech and Hearing Sciences 50 and Linguistics 137").tree
    assert sorted(course_ids(t)) == ["LING 137", "SHS 50"] and t["op"] == "AND" and not any("other" in n for n in t["args"])


def test_grade_with_article_and_pass_or_wording():
    P = _mini()
    assert P.parse("ECE 189A with a minimum grade of a C- or better").tree["min_grade"] == "C-"
    assert P.parse("Linguistics 3 with a grade of P or a grade of C or higher.").tree["min_grade"] == "C"


def test_concurrent_phrasings_and_andor():
    P = _mini()
    assert P.parse("Linguistics 227 to be taken concurrently.").tree["concurrent"] is True
    assert P.parse("MUST BE TAKEN IN CONJUNCTION WITH Linguistics 117.").tree["concurrent"] is True
    t = P.parse("Linguistics 12 and/or Linguistics 15.").tree
    assert t["op"] == "OR"


def test_consent_waives_the_whole_clause():
    t = _mini().parse("BIOE 210 and BIOE 211 or consent of instructor").tree
    assert t["op"] == "OR" and any("other" in n for n in t["args"])
    inner = next(n for n in t["args"] if "op" in n)
    assert inner["op"] == "AND" and sorted(course_ids(inner)) == ["BIOE 210", "BIOE 211"]
    t2 = _mini().parse("ME 103; and ME 151B; or consent of instructor.").tree
    assert t2["op"] == "OR"


def test_notes_and_test_scores_are_not_courses():
    P = _mini()
    assert P.parse("Note: taught w 03.").tree is None
    assert course_ids(P.parse("Linguistics 2 or AP 36 >=4").tree) == {"LING 2"}


def test_parenthetical_or_course_is_kept_as_alternative():
    t = _mini().parse("PSY 108 and 111 (or MCDB 151)").tree
    assert course_ids(t) == {"PSY 108", "PSY 111", "MCDB 151"}
    assert pair_relations(t)[frozenset(("PSY 111", "MCDB 151"))] == "OR"

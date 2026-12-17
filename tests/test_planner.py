"""Planner + validator on a tiny hand-built world (no database)."""
from unitree.planner.plan import Data, Planner, check_requirement, validate_plan


def world():
    A = lambda *a: {"op": "AND", "args": list(a)}  # noqa: E731
    c = lambda x, conc=False: {"course": x, "min_grade": None, "concurrent": conc, "or_equivalent": False}  # noqa: E731
    trees = {"B 2": c("A 1"), "C 3": A(c("A 1"), c("B 2")), "D 4": c("C 3"), "L 3": c("C 3", conc=True)}
    qs = ["20271", "20272", "20274", "20281", "20282"]
    pred = {(x, q): (0.9, True) for x in ("A 1", "B 2", "C 3", "D 4", "L 3") for q in qs}
    major = {"type": "all_of", "items": [
        {"type": "slots", "name": "core", "slots": [["D 4"], ["L 3"]], "group": "G"}]}
    return Data(units={k: 4.0 for k in ("A 1", "B 2", "C 3", "D 4", "L 3")}, trees=trees, pred=pred, hist={},
                known={"A 1", "B 2", "C 3", "D 4", "L 3"}, majors={"M": dict(name="Test", status="complete", tree=major)},
                meta={}, pred_quarters=set(qs))


def test_plan_respects_prereq_order_and_caps():
    d = world()
    plan = Planner(d).generate("M", set(), max_units=8, start="20271")
    order = {c["course_id"]: q["quarter"] for q in plan["quarters"] for c in q["courses"]}
    assert order["A 1"] < order["B 2"] < order["C 3"] < order["D 4"]
    assert all(q["units"] <= 8 for q in plan["quarters"])
    assert validate_plan(d, plan, set())["valid"]


def test_completed_courses_are_not_replanned():
    d = world()
    plan = Planner(d).generate("M", {"A 1", "B 2"}, start="20271")
    assert "A 1" not in {c["course_id"] for q in plan["quarters"] for c in q["courses"]}


def test_validator_catches_each_violation_type():
    d = world()
    ok = Planner(d).generate("M", set(), max_units=8, start="20271")
    bad_prereq = {**ok, "quarters": [{"quarter": "20271", "units": 4, "courses": [{"course_id": "D 4", "units": 4}]}], "unplaced": []}
    assert any("prerequisites of D 4" in e for e in validate_plan(d, bad_prereq, set())["errors"])
    over = {**ok, "max_units": 4, "quarters": [{"quarter": "20271", "units": 8, "courses": [{"course_id": "A 1", "units": 4}, {"course_id": "B 2", "units": 4}]}], "unplaced": []}
    assert any("unit cap" in e for e in validate_plan(d, over, set())["errors"])
    incomplete = {**ok, "quarters": ok["quarters"][:1]}
    assert any("requirement not covered" in e for e in validate_plan(d, incomplete, set())["errors"])


def test_concurrent_corequisite_can_share_a_quarter():
    d = world()
    plan = Planner(d).generate("M", {"A 1", "B 2"}, max_units=12, start="20271")
    same = [q for q in plan["quarters"] if {"C 3", "L 3"} <= {c["course_id"] for c in q["courses"]}]
    assert same, "L 3 may be taken concurrently with C 3"


def test_requirement_semantics():
    have = {"A 1"}
    assert check_requirement({"type": "slots", "slots": [["A 1", "B 2"]]}, have, {})[0]
    assert not check_requirement({"type": "choose", "n": 2, "unit": "courses", "pool": ["A 1", "B 2"]}, have, {})[0]
    assert check_requirement({"type": "choose", "n": 4, "unit": "credits", "pool": ["A 1"]}, have, {"A 1": 4})[0]
    assert check_requirement({"type": "unsupported", "name": "x", "kind": "k", "reason": "r"}, set(), {})[0]

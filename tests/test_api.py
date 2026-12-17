"""API smoke tests against a running Postgres (skipped when the database is not available)."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from unitree import config as C  # noqa: E402


def _db_ready():
    try:
        with create_engine(C.DATABASE_URL).connect() as cx:
            return cx.execute(text("select count(*) from offering_predictions")).scalar() > 0
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _db_ready(), reason="database not built (run python -m unitree.pipeline)")


@pytest.fixture(scope="module")
def client():
    from unitree.api.main import app
    with TestClient(app) as c:
        yield c


def test_search_and_detail(client):
    r = client.get("/api/courses/search", params={"q": "cmpsc 130"})
    assert r.status_code == 200 and any(x["course_id"] == "CMPSC 130A" for x in r.json())
    d = client.get("/api/courses/CMPSC 130A").json()
    assert d["prerequisite_tree"]["op"] == "AND"
    assert "shrunk" in d["grades"]["note"]
    shown = [r["gpa_shrunk"] for r in d["grades"]["by_instructor"] if not r.get("hidden") and r.get("gpa_shrunk") is not None]
    assert shown == sorted(shown, reverse=True)  # highest shrunk GPA first


def test_hidden_cells_expose_no_grades(client):
    d = client.get("/api/courses/CMPSC 130A").json()
    for x in d["grades"]["by_instructor"]:
        if x.get("hidden"):
            assert "gpa" not in x and x["n_students"] < 10


def test_eligible_respects_prereqs(client):
    none = client.post("/api/eligible", json={"completed": [], "quarter": "20271"}).json()
    ids = {c["course_id"] for c in client.post("/api/eligible", json={"completed": [], "quarter": "20271", "only_offered": False, "subject": "CMPSC"}).json()["courses"]}
    assert "CMPSC 130A" not in ids and none["total"] > 0
    done = ["CMPSC 40", "CMPSC 24", "PSTAT 120A"]
    some = client.post("/api/eligible", json={"completed": done, "quarter": "20271", "only_offered": False, "subject": "CMPSC"}).json()
    assert "CMPSC 130A" in {c["course_id"] for c in some["courses"]}


def test_plan_endpoint_is_validated(client):
    majors = client.get("/api/majors").json()
    cs = next(m for m in majors if m["name"].startswith("Computer Science - BS"))
    r = client.post("/api/plan", json={"major_id": cs["major_id"], "completed": [], "max_units": 18}).json()
    assert r["plan"]["quarters"] and "valid" in r["validation"]
    assert all(q["units"] <= 18 for q in r["plan"]["quarters"])


def test_gpa_mode_plan_is_valid_and_reports_expected_gpa(client):
    """GPA mode must never break a plan that the default mode gets right."""
    majors = [x["major_id"] for x in client.get("/api/majors").json() if x["parse_status"] == "complete"]
    checked = 0
    for mid in majors[:12]:
        d = client.post("/api/plan", json=dict(major_id=mid, completed=[], objective="fewest")).json()
        if not d["validation"]["valid"]:
            continue
        j = client.post("/api/plan", json=dict(major_id=mid, completed=[], objective="gpa")).json()
        assert j["validation"]["valid"], (mid, j["validation"]["errors"][:2])
        if j["plan"].get("expected_gpa") is not None:
            assert 0 <= j["plan"]["expected_gpa"] <= 4 and all(0 <= q["expected_gpa"] <= 4 for q in j["plan"]["quarters"])
        checked += 1
    assert checked >= 3
    assert client.post("/api/plan", json=dict(major_id=majors[0], completed=[], objective="nonsense")).status_code == 422


def test_plan_risk_range_and_wording(client):
    r = client.post("/api/plan/risk", json=dict(major_id="BA_PRCOM", completed=[], start="20271", samples=100)).json()
    assert r["in_validated_range"] is True and 0 <= r["risk"]["p_on_time"] <= 1
    assert "not the chance that a student graduates" in r["disclaimer"]
    assert r["validated"] is False or r["status"] == "validated"
    long = [m for m in client.get("/api/majors").json() if m["name"].startswith("Computer Science - BS")][0]["major_id"]
    r2 = client.post("/api/plan/risk", json=dict(major_id=long, completed=[], start="20271", samples=100)).json()
    assert r2["in_validated_range"] is False   # a plan longer than the model window gets no percentage


def test_input_validation_rejects_bad_quarters_and_limits(client):
    for body in ({"major_id": "BS_CMPEN", "start": "abc"}, {"major_id": "BS_CMPEN", "start": "20279"}):
        assert client.post("/api/plan", json=body).status_code == 422
    assert client.post("/api/eligible", json={"quarter": "x"}).status_code == 422
    assert client.get("/api/courses/search", params={"q": "cmpsc", "limit": -1}).status_code == 422
    assert client.post("/api/plan/risk", json={"major_id": "BA_PRCOM", "samples": 5000}).status_code == 422

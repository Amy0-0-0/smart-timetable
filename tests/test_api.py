"""Stage 2 API tests: login, upload, check, generate, publish, views, CSV."""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.db import new_session
from app.models import Room, ScheduledSession, TimetableRun
from tests.conftest import ROOT


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


def login(client, username, password):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def upload(client, headers, path):
    with open(path, "rb") as fh:
        return client.post("/api/upload", headers=headers, files={"file": (path.name, fh, "application/json")})


def upload_json(client, headers, raw, name="seed.json"):
    data = json.dumps(raw).encode("utf-8")
    return client.post("/api/upload", headers=headers, files={"file": (name, data, "application/json")})


def generate(client, headers, limit=15):
    return client.post("/api/generate", headers=headers, json={"time_limit_seconds": limit})


# --- login and roles ---------------------------------------------------------

def test_login_and_sample_accounts(client):
    r = client.post("/api/login", json={"username": "admin", "password": "admin123"})
    assert r.status_code == 200
    assert r.json()["user"]["role"] == "admin"
    assert client.post("/api/login", json={"username": "admin", "password": "bad"}).status_code == 401
    assert client.post("/api/login", json={"username": "nobody", "password": "x"}).status_code == 401

    for username, password, role in [
        ("ahmed", "teacher123", "teacher"),
        ("student1", "student123", "student"),
        ("sara", "student123", "student"),
    ]:
        r = client.post("/api/login", json={"username": username, "password": password})
        assert r.status_code == 200
        assert r.json()["user"]["role"] == role
        me = client.get("/api/me", headers={"Authorization": "Bearer " + r.json()["token"]})
        assert me.status_code == 200
        assert me.json()["username"] == username

    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"Authorization": "Bearer bad.token"}).status_code == 401


def test_roles_cannot_do_admin_actions(client):
    student = login(client, "student1", "student123")
    teacher = login(client, "ahmed", "teacher123")
    for headers in (student, teacher):
        assert upload(client, headers, ROOT / "seed.json").status_code == 403
        assert client.get("/api/check", headers=headers).status_code == 403
        assert generate(client, headers).status_code == 403
        assert client.get("/api/runs", headers=headers).status_code == 403
        assert client.post("/api/runs/1/publish", headers=headers).status_code == 403


# --- upload and check ---------------------------------------------------------

def test_upload_and_check_data(client):
    admin = login(client, "admin", "admin123")
    r = upload(client, admin, ROOT / "seed.json")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"] == {
        "rooms": 4, "teachers": 4, "cohorts": 2, "courses": 8,
        "repeaters": 2, "teacher_unavailability": 2,
    }
    assert body["solvable"] is True
    assert body["reasons"] == []

    check = client.get("/api/check", headers=admin)
    assert check.status_code == 200
    assert check.json()["valid"] is True
    assert check.json()["counts"]["courses"] == 8


def test_invalid_upload_is_rejected_and_nothing_is_saved(client):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    raw = json.loads((ROOT / "seed.json").read_text(encoding="utf-8"))
    raw["courses"][0]["teacher"] = "Dr. Nobody"
    r = upload_json(client, admin, raw)
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert any("Dr. Nobody" in p for p in detail["problems"])
    # The old valid data is still there.
    data = client.get("/api/check", headers=admin).json()
    assert data["valid"] is True
    assert data["counts"]["courses"] == 8

    r = client.post(
        "/api/upload",
        headers=admin,
        files={"file": ("bad.json", b"not json", "application/json")},
    )
    assert r.status_code == 400
    assert "not valid JSON" in r.json()["detail"]["message"]


def test_check_reports_missing_data(client):
    admin = login(client, "admin", "admin123")
    r = client.get("/api/check", headers=admin)
    assert r.status_code == 200
    assert r.json()["valid"] is False
    assert any("no timetable data" in p for p in r.json()["problems"])
    g = generate(client, admin)
    assert g.status_code == 400
    assert "no timetable data" in g.json()["detail"]["message"]


# --- generate uses the database only -----------------------------------------

def test_generate_uses_database_data_and_never_reloads_a_seed(client):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "broken.json").status_code == 200
    r = generate(client, admin)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "infeasible"
    assert "lab room with capacity" in body["message"]
    assert body["published"] is False

    # The database still holds the broken data; a second generate must fail again.
    r2 = generate(client, admin)
    assert r2.json()["status"] == "infeasible"
    assert "lab room with capacity" in r2.json()["message"]

    session = new_session(client.app.state.engine)
    try:
        assert session.query(Room).filter_by(kind="lab").first().capacity == 5
        assert session.query(TimetableRun).count() == 2
        assert all(run.status == "infeasible" for run in session.query(TimetableRun))
    finally:
        session.close()


# --- full flow: upload -> check -> generate -> publish -> views -> CSV --------

def test_full_flow_from_upload_to_student_view(client):
    admin = login(client, "admin", "admin123")
    teacher = login(client, "ahmed", "teacher123")
    student1 = login(client, "student1", "student123")   # CS-1, no extra courses
    student2 = login(client, "student2", "student123")   # CS-2, no extra courses
    sara = login(client, "sara", "student123")           # CS-2 repeater, extra Algorithms
    omar = login(client, "omar", "student123")           # CS-1 repeater, extra Data Structures

    # Before any publish, views say there is nothing.
    assert client.get("/api/timetable", headers=student1).status_code == 404

    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    assert client.get("/api/check", headers=admin).json()["valid"] is True

    gen = generate(client, admin).json()
    assert gen["status"] in ("optimal", "feasible"), gen
    assert gen["run_id"] >= 1
    run_id = gen["run_id"]

    runs = client.get("/api/runs", headers=admin).json()["runs"]
    assert runs[0]["id"] == run_id
    assert runs[0]["published"] is False

    # Admin can preview the draft.
    draft = client.get(f"/api/runs/{run_id}", headers=admin)
    assert draft.status_code == 200
    draft = draft.json()
    assert draft["view"] == "admin"
    assert draft["days"] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    assert len(draft["sessions"]) == 24  # 17 theory credits + 7 lab credits

    # The draft is hidden from teacher and student until it is published.
    assert client.get(f"/api/runs/{run_id}", headers=teacher).status_code == 404
    assert client.get("/api/timetable", headers=student1).status_code == 404
    assert client.get(f"/api/runs/{run_id}/export.csv", headers=student1).status_code == 404

    # Publish.
    pub = client.post(f"/api/runs/{run_id}/publish", headers=admin)
    assert pub.status_code == 200, pub.text
    assert pub.json()["run"]["published"] is True
    assert pub.json()["run"]["published_at"] is not None
    assert client.get("/api/runs", headers=admin).json()["runs"][0]["published"] is True

    # Student view: own cohort only.
    v1 = client.get("/api/timetable", headers=student1).json()
    assert v1["view"] == "student"
    assert v1["days"] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert {s["cohort"] for s in v1["sessions"]} == {"CS-1"}
    expected_cs1 = {"Algorithms": 3, "Databases": 3, "Maths": 3, "Networks": 3}
    counts = {}
    for s in v1["sessions"]:
        counts[s["course"]] = counts.get(s["course"], 0) + 1
    assert counts == expected_cs1
    assert all(s["extra"] is False for s in v1["sessions"])
    assert v1["repeater"] is None

    v2 = client.get("/api/timetable", headers=student2).json()
    assert v2["days"] == ["Mon", "Tue", "Wed", "Thu"]
    assert {s["cohort"] for s in v2["sessions"]} == {"CS-2"}
    assert {s["course"] for s in v2["sessions"]} == {
        "Programming", "Data Structures", "Operating Systems", "Web Development",
    }

    # Repeater Sara sees CS-2 classes plus Algorithms, marked as extra.
    vs = client.get("/api/timetable", headers=sara).json()
    assert vs["repeater"] == {"name": "Sara", "extra_courses": ["Algorithms"]}
    courses_sara = {s["course"] for s in vs["sessions"]}
    assert courses_sara == {
        "Programming", "Data Structures", "Operating Systems", "Web Development", "Algorithms",
    }
    extras = [s for s in vs["sessions"] if s["extra"]]
    assert {s["course"] for s in extras} == {"Algorithms"}
    assert {s["cohort"] for s in extras} == {"CS-1"}
    # Sara must see every Algorithms session (2 theory + 1 lab), also on Friday.
    assert len(extras) == 3
    assert sorted(s["kind"] for s in extras) == ["lab", "theory", "theory"]
    assert len(vs["sessions"]) == 15
    assert "Fri" in vs["days"]

    # Repeater Omar sees CS-1 classes plus Data Structures.
    vo = client.get("/api/timetable", headers=omar).json()
    assert vo["repeater"] == {"name": "Omar", "extra_courses": ["Data Structures"]}
    assert {s["course"] for s in vo["sessions"]} == {
        "Algorithms", "Databases", "Maths", "Networks", "Data Structures",
    }
    assert {s["course"] for s in vo["sessions"] if s["extra"]} == {"Data Structures"}
    assert len([s for s in vo["sessions"] if s["extra"]]) == 3
    assert len(vo["sessions"]) == 15

    # Teacher view: only Dr. Ahmed's courses (Algorithms in CS-1, Programming in CS-2).
    vt = client.get("/api/timetable", headers=teacher).json()
    assert vt["view"] == "teacher"
    assert vt["title"] == "Dr. Ahmed"
    assert {s["teacher"] for s in vt["sessions"]} == {"Dr. Ahmed"}
    assert {s["course"] for s in vt["sessions"]} == {"Algorithms", "Programming"}
    assert set(vt["days"]) == {"Mon", "Tue", "Wed", "Thu", "Fri"}
    full = client.get("/api/timetable", headers=admin).json()
    ahmed_full = [s for s in full["sessions"] if s["teacher"] == "Dr. Ahmed"]
    assert len(vt["sessions"]) == len(ahmed_full)

    # Teacher Karim: no Friday sessions (unavailable all day Friday).
    karim = login(client, "karim", "teacher123")
    vk = client.get("/api/timetable", headers=karim).json()
    assert {s["course"] for s in vk["sessions"]} == {"Maths", "Operating Systems"}
    assert all(s["day"] != "Fri" for s in vk["sessions"])

    # CSV export: full for admin, filtered for student.
    csv_all = client.get(f"/api/runs/{run_id}/export.csv", headers=admin)
    assert csv_all.status_code == 200
    assert csv_all.headers["content-type"].startswith("text/csv")
    lines = csv_all.text.strip().splitlines()
    assert lines[0] == "Day,Start,End,Cohort,Course,Kind,Teacher,Room"
    assert len(lines) == 25
    csv_sara = client.get(f"/api/runs/{run_id}/export.csv", headers=sara)
    assert csv_sara.status_code == 200
    assert csv_sara.text.count("Algorithms (extra)") == 3
    assert "Maths" not in csv_sara.text


# --- publish rules ------------------------------------------------------------

def test_only_a_draft_that_passes_the_clash_checker_can_be_published(client):
    admin = login(client, "admin", "admin123")
    student = login(client, "student1", "student123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    run_id = generate(client, admin).json()["run_id"]

    # Break the saved draft: move one theory session into a class room after
    # changing the rooms so the checker finds a capacity problem.
    eng = client.app.state.engine
    session = new_session(eng)
    try:
        for room in session.query(Room).filter_by(kind="class"):
            room.capacity = 1
        session.commit()
        # Also remove one session so the session count rule fails.
        first = session.query(ScheduledSession).filter_by(run_id=run_id).first()
        session.delete(first)
        session.commit()
    finally:
        session.close()

    r = client.post(f"/api/runs/{run_id}/publish", headers=admin)
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "clash checker rejected" in detail["message"]
    assert any("capacity" in p for p in detail["problems"])
    assert any("expected" in p for p in detail["problems"])

    assert client.get("/api/runs", headers=admin).json()["runs"][0]["published"] is False
    assert client.get("/api/timetable", headers=student).status_code == 404

    # Restore valid data, make a fresh valid draft, and publish that one.
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    new_id = generate(client, admin).json()["run_id"]
    assert client.post(f"/api/runs/{new_id}/publish", headers=admin).status_code == 200
    assert client.get("/api/timetable", headers=student).status_code == 200


def test_infeasible_run_cannot_be_published(client):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "broken.json").status_code == 200
    run_id = generate(client, admin).json()["run_id"]
    r = client.post(f"/api/runs/{run_id}/publish", headers=admin)
    assert r.status_code == 400
    assert "cannot be published" in r.json()["detail"]
    assert client.post("/api/runs/9999/publish", headers=admin).status_code == 404


def test_publish_replaces_the_previous_published_run(client):
    admin = login(client, "admin", "admin123")
    student = login(client, "student1", "student123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    first = generate(client, admin).json()["run_id"]
    assert client.post(f"/api/runs/{first}/publish", headers=admin).status_code == 200

    second = generate(client, admin).json()["run_id"]
    assert second != first
    assert client.post(f"/api/runs/{second}/publish", headers=admin).status_code == 200

    runs = {r["id"]: r for r in client.get("/api/runs", headers=admin).json()["runs"]}
    assert runs[first]["published"] is False
    assert runs[second]["published"] is True
    view = client.get("/api/timetable", headers=student).json()
    assert view["run"]["id"] == second
    # The old run is now hidden from students.
    assert client.get(f"/api/runs/{first}", headers=student).status_code == 404
    # Admin can still preview and export the old draft.
    assert client.get(f"/api/runs/{first}", headers=admin).status_code == 200
    assert client.get(f"/api/runs/{first}/export.csv", headers=admin).status_code == 200


def test_uploading_a_new_seed_removes_old_runs(client):
    admin = login(client, "admin", "admin123")
    student = login(client, "student1", "student123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    run_id = generate(client, admin).json()["run_id"]
    assert client.post(f"/api/runs/{run_id}/publish", headers=admin).status_code == 200
    assert client.get("/api/timetable", headers=student).status_code == 200

    raw = copy.deepcopy(json.loads((ROOT / "seed.json").read_text(encoding="utf-8")))
    raw["cohorts"][0]["working_days"] = ["Mon", "Tue", "Wed", "Thu"]
    assert upload_json(client, admin, raw).status_code == 200
    assert client.get("/api/runs", headers=admin).json()["runs"] == []
    assert client.get("/api/timetable", headers=student).status_code == 404

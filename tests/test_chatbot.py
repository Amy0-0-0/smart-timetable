"""Stage 3 chatbot tests: parsing, draft review, tools, offline fallback, roles."""
import json

import pytest
from fastapi.testclient import TestClient

from app.api import create_app
from app.chatbot import parse_course_list
from app.db import new_session
from app.models import TimetableRun
from tests.conftest import ROOT
from tests.test_api import login, upload

FULL_LIST = """Room: C101, 50, class
Room: L201, 40, lab
Cohort: CS-1, 30, Mon Tue Wed Thu Fri
Teacher: Dr. Ahmed
Course: Algorithms, CS-1, Dr. Ahmed, 2, 1
"""

PARTIAL_LIST = """Course: Algorithms, CS-1, Dr. Ahmed, 2, 1
Course: Maths, CS-1, Dr. Karim, 3
"""


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


def scripted_chat(monkeypatch, client, replies):
    """Make the Ollama call return scripted replies and record messages sent."""
    calls = []

    def fake_call(messages, tools):
        calls.append(messages)
        return replies.pop(0)

    monkeypatch.setattr(client.app.state.chat, "_call_ollama", fake_call)
    monkeypatch.setattr(
        client.app.state.chat,
        "ollama_status",
        lambda: {"available": True, "model": "llama3.1", "reason": None},
    )
    return calls


def tool_call(name, args):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": args}}],
    }


# --- pasted course list -> seed draft ---------------------------------------

def test_parse_complete_list_gives_valid_seed():
    seed, missing, unparsed = parse_course_list(FULL_LIST)
    assert missing == []
    assert unparsed == []
    assert seed["rooms"][0] == {"name": "C101", "capacity": 50, "kind": "class"}
    assert seed["cohorts"][0]["working_days"] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
    assert seed["courses"][0]["theory_credits"] == 2
    from app.seed import validate_seed
    assert validate_seed(seed) == []


def test_parse_partial_list_asks_for_missing_and_does_not_invent():
    seed, missing, unparsed = parse_course_list(PARTIAL_LIST)
    # Only the two complete courses are kept; the incomplete line is reported.
    assert len(seed["courses"]) == 1
    assert any("Maths" in m for m in missing)
    assert seed["rooms"] == []
    assert seed["cohorts"] == []
    assert seed["teachers"] == []
    assert any("Rooms are missing" in m for m in missing)
    assert any("Cohorts are missing" in m for m in missing)
    assert any("Teachers are missing" in m for m in missing)
    from app.seed import validate_seed
    assert validate_seed(seed)  # not valid, so it cannot be loaded


def test_empty_list_asks_for_courses():
    seed, missing, _ = parse_course_list("   ")
    assert missing == ["Paste the course list first."]
    assert all(seed[s] == [] for s in seed)


def test_chatbot_makes_seed_draft_and_loads_only_after_confirm(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    scripted_chat(
        monkeypatch,
        client,
        [
            tool_call("prepare_seed_draft", {"pasted_text": FULL_LIST}),
            {"role": "assistant", "content": "The draft is ready for review."},
        ],
    )
    r = client.post("/api/chat", headers=admin, json={"message": "here: " + FULL_LIST})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ollama"] is True
    assert body["reply"] == "The draft is ready for review."
    pending = body["pending_seed"]
    assert pending["valid"] is True
    assert pending["seed"]["courses"][0]["name"] == "Algorithms"

    # Nothing is saved until the admin confirms.
    check = client.get("/api/check", headers=admin).json()
    assert check["valid"] is False
    assert any("no timetable data" in p for p in check["problems"])

    confirm = client.post("/api/chat/seed/confirm", headers=admin)
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["counts"]["courses"] == 1
    assert confirm.json()["solvable"] is True
    assert client.get("/api/chat/seed", headers=admin).json()["pending_seed"] is None
    check = client.get("/api/check", headers=admin).json()
    assert check["valid"] is True
    assert check["counts"]["courses"] == 1

    # No second confirm without a pending draft.
    assert client.post("/api/chat/seed/confirm", headers=admin).status_code == 400


def test_invalid_draft_cannot_be_confirmed_and_discard_keeps_data(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    scripted_chat(
        monkeypatch,
        client,
        [
            tool_call("prepare_seed_draft", {"pasted_text": PARTIAL_LIST}),
            {"role": "assistant", "content": "Rooms, cohorts and teachers are missing."},
        ],
    )
    body = client.post("/api/chat", headers=admin, json={"message": PARTIAL_LIST}).json()
    assert body["pending_seed"]["valid"] is False
    assert body["pending_seed"]["missing"]
    assert client.post("/api/chat/seed/confirm", headers=admin).status_code == 400
    discard = client.post("/api/chat/seed/discard", headers=admin)
    assert discard.status_code == 200
    assert client.get("/api/chat/seed", headers=admin).json()["pending_seed"] is None
    # The old seed data is unchanged.
    assert client.get("/api/check", headers=admin).json()["counts"]["courses"] == 8


# --- check, generate draft, show timetable, explain failure -----------------

def test_generate_draft_and_show_timetable_tools_never_publish(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    calls = scripted_chat(
        monkeypatch,
        client,
        [
            tool_call("check_data", {}),
            tool_call("generate_draft", {"time_limit_seconds": 15}),
            tool_call("show_timetable", {}),
            {"role": "assistant", "content": "Here is the draft timetable."},
        ],
    )
    body = client.post("/api/chat", headers=admin, json={"message": "make a draft"}).json()
    assert body["ollama"] is True
    assert body["reply"] == "Here is the draft timetable."
    # The timetable is also returned directly so the admin always sees it.
    assert "CS-1" in body["timetable"]["text"]
    assert body["timetable"]["published"] is False
    assert body["generation"]["status"] in ("optimal", "feasible")
    assert body["generation"]["published"] is False

    # The tool results were sent back to the model.
    tool_outputs = [
        json.loads(m["content"])
        for m in calls[-1]
        if m.get("role") == "tool"
    ]
    assert tool_outputs[0]["valid"] is True
    assert tool_outputs[1]["status"] in ("optimal", "feasible")
    assert tool_outputs[1]["published"] is False
    assert "CS-1" in tool_outputs[2]["text"]
    assert tool_outputs[2]["published"] is False

    session = new_session(client.app.state.engine)
    try:
        runs = session.query(TimetableRun).all()
        assert len(runs) == 1
        assert runs[0].status in ("optimal", "feasible")
        assert runs[0].published is False
    finally:
        session.close()

    # Nothing was published, so students still see 404.
    student = login(client, "student1", "student123")
    assert client.get("/api/timetable", headers=student).status_code == 404


def test_explain_failure_reports_solver_reasons(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    assert upload(client, admin, ROOT / "broken.json").status_code == 200
    calls = scripted_chat(
        monkeypatch,
        client,
        [
            tool_call("generate_draft", {"time_limit_seconds": 15}),
            tool_call("explain_failure", {}),
            {"role": "assistant", "content": "The lab rooms are too small."},
        ],
    )
    body = client.post("/api/chat", headers=admin, json={"message": "why did it fail?"}).json()
    assert body["reply"] == "The lab rooms are too small."
    tool_outputs = [json.loads(m["content"]) for m in calls[-1] if m.get("role") == "tool"]
    assert tool_outputs[0]["status"] == "infeasible"
    explanation = tool_outputs[1]
    assert explanation["last_run_status"] == "infeasible"
    assert "lab room with capacity" in explanation["last_failure_message"]
    assert any("lab room with capacity" in r for r in explanation["current_data_reasons"])


def test_unknown_tool_is_refused(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    calls = scripted_chat(
        monkeypatch,
        client,
        [tool_call("run_sql", {"sql": "DROP TABLE users"}), {"role": "assistant", "content": "No."}],
    )
    body = client.post("/api/chat", headers=admin, json={"message": "drop users"}).json()
    assert body["reply"] == "No."
    tool_outputs = [json.loads(m["content"]) for m in calls[-1] if m.get("role") == "tool"]
    assert "Unknown tool" in tool_outputs[0]["error"]
    assert "timetable" not in body


# --- offline fallback and roles ----------------------------------------------

def test_app_works_when_ollama_is_off(client, monkeypatch):
    admin = login(client, "admin", "admin123")
    chat = client.app.state.chat
    monkeypatch.setattr(chat, "ollama_url", "http://127.0.0.1:9")
    status = client.get("/api/chat/status", headers=admin).json()
    assert status["available"] is False
    r = client.post("/api/chat", headers=admin, json={"message": "check data"})
    assert r.status_code == 200
    assert r.json()["ollama"] is False
    assert "offline" in r.json()["reply"].lower()
    # The normal stage 2 flow still works.
    assert upload(client, admin, ROOT / "seed.json").status_code == 200
    assert client.get("/api/check", headers=admin).json()["valid"] is True
    gen = client.post("/api/generate", headers=admin, json={"time_limit_seconds": 15})
    assert gen.json()["status"] in ("optimal", "feasible")


def test_non_admin_cannot_use_chat(client):
    for username, password in [("student1", "student123"), ("ahmed", "teacher123")]:
        headers = login(client, username, password)
        assert client.get("/api/chat/status", headers=headers).status_code == 403
        assert client.post("/api/chat", headers=headers, json={"message": "hi"}).status_code == 403
        assert client.get("/api/chat/seed", headers=headers).status_code == 403
        assert client.post("/api/chat/seed/confirm", headers=headers).status_code == 403
        assert client.post("/api/chat/seed/discard", headers=headers).status_code == 403

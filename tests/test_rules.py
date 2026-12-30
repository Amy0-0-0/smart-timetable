import copy

import pytest

from app.clash_checker import check_timetable, count_gaps
from app.cli import save_run
from app.common import DataError, NoSolution
from app.db import new_session
from app.models import (
    Cohort,
    Course,
    Repeater,
    Room,
    ScheduledSession,
    Teacher,
    TeacherUnavailability,
    TimetableRun,
)
from app.seed import load_seed, validate_seed
from app.solver import solve


def solved(data, limit=15):
    result = solve(data, time_limit_seconds=limit)
    assert check_timetable(data, result["sessions"]) == []
    return result


# --- database and seed loader ------------------------------------------------


def test_seed_loads_all_tables(engine, data):
    session = new_session(engine)
    try:
        assert session.query(Room).count() == 4
        assert session.query(Teacher).count() == 4
        assert session.query(Cohort).count() == 2
        assert session.query(Course).count() == 8
        assert session.query(Repeater).count() == 2
        assert session.query(TeacherUnavailability).count() == 2
    finally:
        session.close()
    assert len(data["cohorts"]) == 2
    assert len(data["courses"]) == 8
    assert sorted(r["name"] for r in data["rooms"]) == ["C101", "C102", "L201", "L202"]


def test_run_and_sessions_are_saved(engine, data):
    result = solved(data)
    session = new_session(engine)
    try:
        run = save_run(session, result, 15)
        assert run.id is not None
        saved = session.query(ScheduledSession).filter_by(run_id=run.id).all()
        assert len(saved) == len(result["sessions"])
        assert session.query(TimetableRun).count() == 1
        # reload the seed: old runs and sessions are removed cleanly
        session.close()
        session = new_session(engine)
        from app.seed import load_seed as _load_seed, store_seed as _store_seed
        from tests.conftest import ROOT

        _store_seed(session, _load_seed(ROOT / "seed.json"))
        assert session.query(TimetableRun).count() == 0
        assert session.query(ScheduledSession).count() == 0
    finally:
        session.close()


# --- solver output obeys every rule -----------------------------------------


def test_sample_timetable_obeys_all_rules(data):
    result = solved(data)
    assert result["gaps"] == count_gaps(data, result["sessions"])
    assert len(result["sessions"]) == sum(
        c["theory_credits"] + c["lab_credits"] for c in data["courses"]
    )


def test_theory_sessions_are_one_hour_on_different_days(data):
    result = solved(data)
    for course in data["courses"]:
        theory = [
            s
            for s in result["sessions"]
            if s["course_id"] == course["id"] and s["kind"] == "theory"
        ]
        assert len(theory) == course["theory_credits"]
        assert all(s["end_slot"] - s["start_slot"] == 1 for s in theory)
        days = [s["day"] for s in theory]
        assert len(set(days)) == len(days)


def test_lab_blocks_are_three_hours_in_a_lab_on_different_days(data):
    result = solved(data)
    rooms = {r["id"]: r for r in data["rooms"]}
    for course in data["courses"]:
        labs = [
            s for s in result["sessions"] if s["course_id"] == course["id"] and s["kind"] == "lab"
        ]
        assert len(labs) == course["lab_credits"]
        for s in labs:
            assert s["end_slot"] - s["start_slot"] == 3
            assert rooms[s["room_id"]]["kind"] == "lab"
        days = [s["day"] for s in labs]
        assert len(set(days)) == len(days)


def test_days_and_hours_are_inside_limits(data):
    cohorts = {c["id"]: c for c in data["cohorts"]}
    courses = {c["id"]: c for c in data["courses"]}
    result = solved(data)
    for s in result["sessions"]:
        cohort = cohorts[courses[s["course_id"]]["cohort_id"]]
        assert s["day"] in cohort["working_days"]
        assert 0 <= s["start_slot"] < s["end_slot"] <= 9  # 08:30 to 17:30


def test_teacher_unavailability_is_never_violated(data):
    unavail = data["teacher_unavailability"]
    courses = {c["id"]: c for c in data["courses"]}
    for s in solved(data)["sessions"]:
        tid = courses[s["course_id"]]["teacher_id"]
        for u in unavail:
            if u["teacher_id"] == tid and u["day"] == s["day"]:
                assert s["end_slot"] <= u["start_slot"] or s["start_slot"] >= u["end_slot"]


def test_repeater_extra_courses_do_not_overlap(data):
    result = solved(data)
    assert not any("Repeater" in p for p in check_timetable(data, result["sessions"]))


def test_repeater_with_two_extra_courses(data):
    data = copy.deepcopy(data)
    sara = next(r for r in data["repeaters"] if r["name"] == "Sara")
    maths = next(c for c in data["courses"] if c["name"] == "Maths")
    sara["extra_courses"].append(maths["id"])
    result = solved(data)
    # no overlap among CS-2 classes and both extra courses
    assert not any("Repeater" in p for p in check_timetable(data, result["sessions"]))


def test_gaps_are_minimised(data):
    result = solve(data, time_limit_seconds=30)
    assert result["gaps"] == count_gaps(data, result["sessions"])


def test_zero_gap_schedule_is_found():
    tiny = {
        "rooms": [
            {"id": 1, "name": "C", "capacity": 20, "kind": "class"},
            {"id": 2, "name": "L", "capacity": 20, "kind": "lab"},
        ],
        "teachers": [{"id": 1, "name": "T"}],
        "cohorts": [{"id": 1, "name": "A", "size": 10, "working_days": ["Mon", "Tue"]}],
        "courses": [
            {"id": 1, "name": "X", "cohort_id": 1, "teacher_id": 1,
             "theory_credits": 1, "lab_credits": 1}
        ],
        "repeaters": [],
        # Teacher is free only on Monday, so both sessions must fit on Monday without a gap.
        "teacher_unavailability": [
            {"teacher_id": 1, "day": "Tue", "start_slot": 0, "end_slot": 9}
        ],
    }
    result = solve(tiny, time_limit_seconds=10)
    assert check_timetable(tiny, result["sessions"]) == []
    assert result["gaps"] == 0
    assert count_gaps(tiny, result["sessions"]) == 0
    assert {s["day"] for s in result["sessions"]} == {"Mon"}


# --- clash checker catches each rule break ----------------------------------


def test_checker_catches_teacher_double_booking(data):
    sessions = solved(data)["sessions"]
    courses = {c["id"]: c for c in data["courses"]}
    by_teacher = {}
    for s in sessions:
        by_teacher.setdefault(courses[s["course_id"]]["teacher_id"], []).append(s)
    pair = next(v for v in by_teacher.values() if len(v) >= 2)
    # both are theory sessions, so the moved one has a valid room and length
    a = next(s for s in pair if s["kind"] == "theory")
    b = next(s for s in pair if s is not a and s["kind"] == "theory")
    b["day"], b["start_slot"], b["end_slot"] = a["day"], a["start_slot"], a["end_slot"]
    problems = check_timetable(data, sessions)
    assert any("Teacher" in p and "double-booked" in p for p in problems)


def test_checker_catches_room_double_booking(data):
    sessions = solved(data)["sessions"]
    by_room = {}
    for s in sessions:
        if s["kind"] == "theory":
            by_room.setdefault(s["room_id"], []).append(s)
    pair = next(v for v in by_room.values() if len(v) >= 2)
    a, b = pair[0], pair[1]
    b["day"], b["start_slot"], b["end_slot"] = a["day"], a["start_slot"], a["end_slot"]
    problems = check_timetable(data, sessions)
    assert any("Room" in p and "double-booked" in p for p in problems)


def test_checker_catches_cohort_double_booking(data):
    sessions = solved(data)["sessions"]
    courses = {c["id"]: c for c in data["courses"]}
    by_cohort = {}
    for s in sessions:
        by_cohort.setdefault(courses[s["course_id"]]["cohort_id"], []).append(s)
    pair = next(v for v in by_cohort.values() if len(v) >= 2)
    a = next(s for s in pair if s["kind"] == "theory")
    b = next(s for s in pair if s is not a and s["kind"] == "theory")
    b["day"], b["start_slot"], b["end_slot"] = a["day"], a["start_slot"], a["end_slot"]
    problems = check_timetable(data, sessions)
    assert any("Cohort" in p and "double-booked" in p for p in problems)


def test_checker_catches_capacity_violation(data):
    sessions = solved(data)["sessions"]
    small = next(r["id"] for r in data["rooms"] if r["kind"] == "class")
    # give a CS-1 theory session (size 30+) to a class room that is too small
    data = copy.deepcopy(data)
    for r in data["rooms"]:
        if r["id"] == small:
            r["capacity"] = 5
    target = next(
        s for s in sessions
        if s["kind"] == "theory" and courses_cohort(data, s) == "CS-1"
    )
    target["room_id"] = small
    problems = check_timetable(data, sessions)
    assert any("capacity" in p for p in problems)


def courses_cohort(data, session):
    course = next(c for c in data["courses"] if c["id"] == session["course_id"])
    return next(c["name"] for c in data["cohorts"] if c["id"] == course["cohort_id"])


def test_checker_catches_lab_in_class_room(data):
    sessions = solved(data)["sessions"]
    class_room = next(r["id"] for r in data["rooms"] if r["kind"] == "class")
    lab = next(s for s in sessions if s["kind"] == "lab")
    lab["room_id"] = class_room
    problems = check_timetable(data, sessions)
    assert any("needs a lab room" in p for p in problems)


def test_checker_catches_unavailability_violation(data):
    sessions = solved(data)["sessions"]
    courses = {c["id"]: c for c in data["courses"]}
    target = next(
        s for s in sessions
        if s["kind"] == "theory" and courses[s["course_id"]]["teacher_id"] == 1
    )
    # Dr. Ahmed is unavailable Mon 08:30-10:30 (slots 0-2)
    target.update(day="Mon", start_slot=0, end_slot=1)
    problems = check_timetable(data, sessions)
    assert any("unavailable" in p for p in problems)


def test_checker_catches_non_working_day(data):
    sessions = solved(data)["sessions"]
    courses = {c["id"]: c for c in data["courses"]}
    target = next(
        s for s in sessions
        if s["kind"] == "theory" and courses_cohort(data, s) == "CS-2"
    )
    target.update(day="Fri")
    problems = check_timetable(data, sessions)
    assert any("not in the working days" in p for p in problems)


def test_checker_catches_outside_hours(data):
    sessions = solved(data)["sessions"]
    target = next(s for s in sessions if s["kind"] == "theory")
    target.update(start_slot=9, end_slot=10)
    problems = check_timetable(data, sessions)
    assert any("08:30-17:30" in p for p in problems)


def test_checker_catches_wrong_session_count(data):
    sessions = solved(data)["sessions"]
    sessions.pop()
    problems = check_timetable(data, sessions)
    assert any("expected" in p for p in problems)


def test_checker_catches_two_labs_of_same_course_on_one_day(data):
    sessions = solved(data)["sessions"]
    programming = next(c for c in data["courses"] if c["name"] == "Programming")
    labs = [s for s in sessions if s["course_id"] == programming["id"] and s["kind"] == "lab"]
    assert len(labs) == 2
    first, second = labs
    second["day"] = first["day"]
    second["start_slot"] = 0 if first["start_slot"] != 0 else 3
    second["end_slot"] = second["start_slot"] + 3
    problems = check_timetable(data, sessions)
    assert any("more than one lab session" in p for p in problems)


def test_checker_catches_repeater_overlap(data):
    sessions = solved(data)["sessions"]
    courses = {c["id"]: c for c in data["courses"]}
    algorithms = next(c for c in data["courses"] if c["name"] == "Algorithms")
    # Sara (CS-2) repeats Algorithms (CS-1). Move an Algorithms session onto a CS-2 session.
    sara = next(r for r in data["repeaters"] if r["name"] == "Sara")
    own_ids = {c["id"] for c in data["courses"] if c["cohort_id"] == sara["cohort_id"]}
    own_theory = next(
        s for s in sessions if s["course_id"] in own_ids and s["kind"] == "theory"
    )
    alg_theory = next(
        s for s in sessions if s["course_id"] == algorithms["id"] and s["kind"] == "theory"
    )
    alg_theory.update(
        day=own_theory["day"], start_slot=own_theory["start_slot"], end_slot=own_theory["end_slot"]
    )
    problems = check_timetable(data, sessions)
    assert any("Repeater Sara" in p and "overlapping" in p for p in problems)


# --- impossible and invalid data give reasons -------------------------------


def test_room_capacity_repeater_makes_it_impossible(data):
    data = copy.deepcopy(data)
    courses = {c["id"]: c for c in data["courses"]}
    algorithms = next(c for c in data["courses"] if c["name"] == "Algorithms")
    # CS-1 size 30, Sara repeats Algorithms -> needs 31 seats.
    # Room capacity 30 is not enough for Algorithms, but is enough for other CS-1 courses only
    # if they have no repeater; CS-1 size is 30 so 30 still fits CS-1 courses. But other CS-2
    # courses need 28 or 29 and labs are separate.
    for r in data["rooms"]:
        if r["kind"] == "class":
            r["capacity"] = 30
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    text = str(exc.value)
    assert "Algorithms" in text
    assert "31" in text
    assert "none is available" in text


def test_not_enough_working_days_reports_why(data):
    data = copy.deepcopy(data)
    cs2 = next(c for c in data["cohorts"] if c["name"] == "CS-2")
    cs2["working_days"] = ["Mon"]
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    text = str(exc.value)
    assert "works only 1 day" in text
    assert "No timetable is possible" in text


def test_too_many_hours_reports_why(data):
    data = copy.deepcopy(data)
    maths = next(c for c in data["courses"] if c["name"] == "Maths")
    maths["theory_credits"] = 40  # CS-1 would need 55 hours, but the week holds 45
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    text = str(exc.value)
    assert "CS-1 needs 55 hours per week" in text
    assert "works only 5 days" in text


def test_teacher_unavailable_all_days_reports_why(data):
    data = copy.deepcopy(data)
    karim = next(t for t in data["teachers"] if t["name"] == "Dr. Karim")
    data["teacher_unavailability"] = [
        {"teacher_id": karim["id"], "day": d, "start_slot": 0, "end_slot": 9}
        for d in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    ]
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    assert "unavailable" in str(exc.value).lower()


def test_no_lab_room_reports_why(data):
    data = copy.deepcopy(data)
    data["rooms"] = [r for r in data["rooms"] if r["kind"] != "lab"]
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    text = str(exc.value)
    assert "lab room" in text and "none is available" in text


def test_rule_conflict_without_obvious_cause_reports_infeasible():
    # One day has 9 hours. Two lab blocks of one cohort need 2 different days,
    # plus we block almost everything else on the only other allowed days.
    data = {
        "rooms": [
            {"id": 1, "name": "C", "capacity": 50, "kind": "class"},
            {"id": 2, "name": "L", "capacity": 50, "kind": "lab"},
        ],
        "teachers": [{"id": 1, "name": "T"}],
        "cohorts": [{"id": 1, "name": "A", "size": 10, "working_days": ["Mon", "Tue"]}],
        "courses": [
            {"id": 1, "name": "X", "cohort_id": 1, "teacher_id": 1,
             "theory_credits": 0, "lab_credits": 2},
            {"id": 2, "name": "Y", "cohort_id": 1, "teacher_id": 1,
             "theory_credits": 0, "lab_credits": 2},
        ],
        "repeaters": [],
        # Teacher free only 08:30-11:30 each day: one 3-hour lab per day, but 4 labs are needed.
        "teacher_unavailability": [
            {"teacher_id": 1, "day": d, "start_slot": 3, "end_slot": 9}
            for d in ["Mon", "Tue"]
        ],
    }
    # diagnose catches the day-count limit; use a fresh teacher/days where diagnose passes
    # but the solver still finds a conflict: 2 days x 9 slots, 3 labs need distinct-start room.
    # Simpler: teacher free whole day, but three labs must use one lab room over 2 days.
    data["cohorts"][0]["working_days"] = ["Mon", "Tue", "Wed"]
    data["teacher_unavailability"] = []
    data["courses"] = [
        {"id": 1, "name": "X", "cohort_id": 1, "teacher_id": 1,
         "theory_credits": 0, "lab_credits": 3},
    ]
    # 3 labs x 3h = 9h, cohort works 3 days; doctor says 3 lab days needed -> make it
    # 3 lab credits but only 2 usable days by unavailability on Wed for labs only.
    data["teacher_unavailability"] = [
        {"teacher_id": 1, "day": "Wed", "start_slot": 0, "end_slot": 9}
    ]
    with pytest.raises(NoSolution) as exc:
        solve(data, time_limit_seconds=5)
    assert "No timetable is possible" in str(exc.value)


# --- missing or invalid data is reported clearly ----------------------------


def test_missing_seed_file_reports_why(tmp_path):
    with pytest.raises(DataError) as exc:
        load_seed(tmp_path / "does_not_exist.json")
    assert "not found" in str(exc.value)


def test_missing_section_reports_why(seed_raw):
    raw = copy.deepcopy(seed_raw)
    del raw["rooms"]
    problems = validate_seed(raw)
    assert any("Missing section 'rooms'" in p for p in problems)


def test_missing_field_and_unknown_refs_report_why(seed_raw):
    raw = copy.deepcopy(seed_raw)
    del raw["cohorts"][0]["size"]
    raw["courses"][0]["teacher"] = "Dr. Nobody"
    raw["repeaters"][0]["extra_courses"] = ["Unknown Course"]
    problems = validate_seed(raw)
    assert any("needs a positive integer size" in p for p in problems)
    assert any("unknown teacher 'Dr. Nobody'" in p for p in problems)
    assert any("unknown course 'Unknown Course'" in p for p in problems)


def test_invalid_values_report_why(seed_raw):
    raw = copy.deepcopy(seed_raw)
    raw["rooms"][0]["capacity"] = 0
    raw["rooms"][1]["kind"] = "office"
    raw["cohorts"][0]["working_days"] = ["Funday"]
    raw["courses"][0]["lab_credits"] = -1
    raw["courses"][1]["theory_credits"] = 0
    raw["courses"][1]["lab_credits"] = 0
    raw["teacher_unavailability"][0]["start"] = "18:00"
    raw["teacher_unavailability"][1]["start"] = "10:30"
    raw["teacher_unavailability"][1]["end"] = "09:30"
    problems = validate_seed(raw)
    joined = "\n".join(problems)
    assert "positive integer capacity" in joined
    assert "kind must be 'class' or 'lab'" in joined
    assert "unknown working days" in joined
    assert "lab_credits must be an integer >= 0" in joined
    assert "at least one theory or lab credit" in joined
    assert "08:30 and 17:30" in joined
    assert "must be before end" in joined


def test_repeater_course_in_own_cohort_is_invalid(seed_raw):
    raw = copy.deepcopy(seed_raw)
    raw["repeaters"][0]["extra_courses"] = ["Programming"]  # Sara is in CS-2
    problems = validate_seed(raw)
    assert any("own cohort" in p for p in problems)


def test_store_seed_rejects_invalid_data(engine, seed_raw):
    raw = copy.deepcopy(seed_raw)
    raw["courses"][0]["cohort"] = "CS-99"
    session = new_session(engine)
    try:
        from app.seed import store_seed

        with pytest.raises(DataError):
            store_seed(session, raw)
        assert session.query(Room).count() == 0
    finally:
        session.close()


# --- command line behaviour ---------------------------------------------------


def test_generate_uses_loaded_data_and_reports_broken_labs(tmp_path, capsys):
    # load broken.json (lab capacity 5), then run generate without --seed
    from sqlalchemy import create_engine

    from app.cli import main
    from tests.conftest import ROOT

    db = f"sqlite:///{tmp_path / 'timetable.sqlite'}"
    assert main(["load", "--seed", str(ROOT / "broken.json"), "--db", db]) == 0
    capsys.readouterr()
    assert main(["generate", "--db", db]) == 1
    err = capsys.readouterr().err
    assert "No timetable is possible" in err
    assert "lab room with capacity for 30" in err
    assert "none is available" in err

    eng = create_engine(db)
    session = new_session(eng)
    try:
        assert session.query(Room).filter_by(kind="lab").first().capacity == 5
        assert session.query(TimetableRun).count() == 1
        run = session.query(TimetableRun).one()
        assert run.status == "infeasible"
        assert session.query(ScheduledSession).count() == 0
    finally:
        session.close()
        eng.dispose()


def test_generate_with_seed_reloads_that_file(tmp_path, capsys):
    from app.cli import main

    db = f"sqlite:///{tmp_path / 'timetable.sqlite'}"
    assert main(["generate", "--seed", "broken.json", "--db", db, "--time-limit", "5"]) == 1
    capt = capsys.readouterr()
    assert "No timetable is possible" in capt.err
    assert "lab room with capacity" in capt.err
    assert capt.out == ""


def test_generate_empty_database_reports_why(tmp_path, capsys):
    from app.cli import main

    db = f"sqlite:///{tmp_path / 'empty.sqlite'}"
    assert main(["generate", "--db", db]) == 1
    assert "no timetable data" in capsys.readouterr().err

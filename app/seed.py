import json
from pathlib import Path

from app.common import DAYS, DataError, slot_from_time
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

SECTIONS = ["rooms", "teachers", "cohorts", "courses", "repeaters", "teacher_unavailability"]


def load_seed(path):
    p = Path(path)
    if not p.is_file():
        raise DataError(f"Seed file not found: {p}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DataError(f"Seed file is not valid JSON: {exc}") from exc
    return raw


def validate_seed(raw):
    """Check the seed structure and return a list of readable problems."""
    problems = []
    if not isinstance(raw, dict):
        return ["Seed data must be a JSON object."]

    lists = {}
    for section in SECTIONS:
        if section not in raw:
            problems.append(f"Missing section '{section}'.")
        elif not isinstance(raw[section], list):
            problems.append(f"Section '{section}' must be a list.")
        else:
            lists[section] = raw[section]
    if len(lists) != len(SECTIONS):
        return problems

    def check_name(section, item, seen):
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            problems.append(f"{section}: an entry has no name.")
            return None
        if name in seen:
            problems.append(f"{section}: duplicate name '{name}'.")
        seen.add(name)
        return name

    room_names, teacher_names, cohort_names, course_names, repeater_names = (set() for _ in range(5))

    for item in lists["rooms"]:
        if not isinstance(item, dict):
            problems.append("rooms: each entry must be an object.")
            continue
        name = check_name("rooms", item, room_names)
        cap = item.get("capacity")
        if not isinstance(cap, int) or isinstance(cap, bool) or cap <= 0:
            problems.append(f"rooms: '{name}' needs a positive integer capacity.")
        if item.get("kind") not in ("class", "lab"):
            problems.append(f"rooms: '{name}' kind must be 'class' or 'lab'.")

    for item in lists["teachers"]:
        if not isinstance(item, dict):
            problems.append("teachers: each entry must be an object.")
            continue
        check_name("teachers", item, teacher_names)

    for item in lists["cohorts"]:
        if not isinstance(item, dict):
            problems.append("cohorts: each entry must be an object.")
            continue
        name = check_name("cohorts", item, cohort_names)
        size = item.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            problems.append(f"cohorts: '{name}' needs a positive integer size.")
        days = item.get("working_days")
        if not isinstance(days, list) or not days:
            problems.append(f"cohorts: '{name}' needs a non-empty working_days list.")
        else:
            bad = [d for d in days if d not in DAYS]
            if bad:
                problems.append(f"cohorts: '{name}' has unknown working days {bad}; allowed: {DAYS}.")
            if len(set(days)) != len(days):
                problems.append(f"cohorts: '{name}' has duplicate working days.")

    for item in lists["courses"]:
        if not isinstance(item, dict):
            problems.append("courses: each entry must be an object.")
            continue
        name = check_name("courses", item, course_names)
        if item.get("cohort") not in cohort_names:
            problems.append(f"courses: '{name}' refers to unknown cohort '{item.get('cohort')}'.")
        if item.get("teacher") not in teacher_names:
            problems.append(f"courses: '{name}' refers to unknown teacher '{item.get('teacher')}'.")
        theory = item.get("theory_credits")
        lab = item.get("lab_credits")
        if not isinstance(theory, int) or isinstance(theory, bool) or theory < 0:
            problems.append(f"courses: '{name}' theory_credits must be an integer >= 0.")
        if not isinstance(lab, int) or isinstance(lab, bool) or lab < 0:
            problems.append(f"courses: '{name}' lab_credits must be an integer >= 0.")
        if isinstance(theory, int) and isinstance(lab, int) and theory + lab <= 0:
            problems.append(f"courses: '{name}' needs at least one theory or lab credit.")

    cohort_of_course = {
        c.get("name"): c.get("cohort") for c in lists["courses"] if isinstance(c, dict)
    }
    for item in lists["repeaters"]:
        if not isinstance(item, dict):
            problems.append("repeaters: each entry must be an object.")
            continue
        name = check_name("repeaters", item, repeater_names)
        own = item.get("cohort")
        if own not in cohort_names:
            problems.append(f"repeaters: '{name}' refers to unknown cohort '{own}'.")
        extras = item.get("extra_courses")
        if not isinstance(extras, list):
            problems.append(f"repeaters: '{name}' needs an extra_courses list.")
            continue
        if len(set(extras)) != len(extras):
            problems.append(f"repeaters: '{name}' lists an extra course twice.")
        for course in extras:
            if course not in course_names:
                problems.append(f"repeaters: '{name}' refers to unknown course '{course}'.")
            elif cohort_of_course.get(course) == own:
                problems.append(
                    f"repeaters: '{name}' has extra course '{course}' in their own cohort '{own}'."
                )

    for item in lists["teacher_unavailability"]:
        if not isinstance(item, dict):
            problems.append("teacher_unavailability: each entry must be an object.")
            continue
        teacher = item.get("teacher")
        if teacher not in teacher_names:
            problems.append(f"teacher_unavailability: unknown teacher '{teacher}'.")
        day = item.get("day")
        if day not in DAYS:
            problems.append(f"teacher_unavailability: unknown day '{day}' for '{teacher}'.")
        start, end = item.get("start"), item.get("end")
        try:
            s = slot_from_time(start)
            e = slot_from_time(end)
            if s >= e:
                problems.append(
                    f"teacher_unavailability: start {start} must be before end {end} for '{teacher}'."
                )
        except ValueError as exc:
            problems.append(f"teacher_unavailability: {exc} for '{teacher}'.")

    return problems


def store_seed(session, raw):
    """Replace all seed data in the database with the given seed object."""
    problems = validate_seed(raw)
    if problems:
        raise DataError("Seed data is not valid:\n- " + "\n- ".join(problems))

    for model in (
        ScheduledSession,
        TimetableRun,
        TeacherUnavailability,
        Repeater,
        Course,
        Cohort,
        Teacher,
        Room,
    ):
        session.query(model).delete()

    teachers = {}
    for item in raw["teachers"]:
        t = Teacher(name=item["name"])
        session.add(t)
        teachers[item["name"]] = t
    cohorts = {}
    for item in raw["cohorts"]:
        c = Cohort(name=item["name"], size=item["size"], working_days=list(item["working_days"]))
        session.add(c)
        cohorts[item["name"]] = c
    rooms = {}
    for item in raw["rooms"]:
        r = Room(name=item["name"], capacity=item["capacity"], kind=item["kind"])
        session.add(r)
        rooms[item["name"]] = r
    courses = {}
    for item in raw["courses"]:
        c = Course(
            name=item["name"],
            cohort=cohorts[item["cohort"]],
            teacher=teachers[item["teacher"]],
            theory_credits=item["theory_credits"],
            lab_credits=item["lab_credits"],
        )
        session.add(c)
        courses[item["name"]] = c
    for item in raw["repeaters"]:
        session.add(
            Repeater(
                name=item["name"],
                cohort=cohorts[item["cohort"]],
                extra_courses=list(item["extra_courses"]),
            )
        )
    for item in raw["teacher_unavailability"]:
        session.add(
            TeacherUnavailability(
                teacher=teachers[item["teacher"]],
                day=item["day"],
                start_slot=slot_from_time(item["start"]),
                end_slot=slot_from_time(item["end"]),
            )
        )
    session.commit()
    return {
        "rooms": len(raw["rooms"]),
        "teachers": len(raw["teachers"]),
        "cohorts": len(raw["cohorts"]),
        "courses": len(raw["courses"]),
        "repeaters": len(raw["repeaters"]),
        "teacher_unavailability": len(raw["teacher_unavailability"]),
    }


def fetch_data(session):
    """Read the stored data as plain dicts for the solver and clash checker."""
    teachers = {t.id: t.name for t in session.query(Teacher)}
    cohorts_by_id = {c.id: c for c in session.query(Cohort)}
    courses = list(session.query(Course))
    course_name_to_id = {c.name: c.id for c in courses}
    rooms = list(session.query(Room))

    data = {
        "rooms": [{"id": r.id, "name": r.name, "capacity": r.capacity, "kind": r.kind} for r in rooms],
        "teachers": [{"id": tid, "name": name} for tid, name in teachers.items()],
        "cohorts": [
            {"id": c.id, "name": c.name, "size": c.size, "working_days": list(c.working_days)}
            for c in cohorts_by_id.values()
        ],
        "courses": [
            {
                "id": c.id,
                "name": c.name,
                "cohort_id": c.cohort_id,
                "teacher_id": c.teacher_id,
                "theory_credits": c.theory_credits,
                "lab_credits": c.lab_credits,
            }
            for c in courses
        ],
        "repeaters": [],
        "teacher_unavailability": [],
    }
    for r in session.query(Repeater).order_by(Repeater.id):
        extra_ids = []
        for name in r.extra_courses:
            if name not in course_name_to_id:
                raise DataError(f"Repeater '{r.name}' refers to unknown course '{name}'.")
            extra_ids.append(course_name_to_id[name])
        data["repeaters"].append(
            {"id": r.id, "name": r.name, "cohort_id": r.cohort_id, "extra_courses": extra_ids}
        )
    for u in session.query(TeacherUnavailability).order_by(TeacherUnavailability.id):
        data["teacher_unavailability"].append(
            {
                "teacher_id": u.teacher_id,
                "day": u.day,
                "start_slot": u.start_slot,
                "end_slot": u.end_slot,
            }
        )
    return data

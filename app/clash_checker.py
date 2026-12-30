"""Independent checker: tests a timetable against every rule."""
from app.common import (
    DAYS,
    LAB_SLOTS,
    SLOTS_PER_DAY,
    is_blocked,
    repeaters_attending,
    time_from_slot,
)


def _slot_label(day, slot):
    return f"{day} {time_from_slot(slot)}"


def count_gaps(data, scheduled):
    """Count free hours between the first and last class of each cohort and day."""
    total = 0
    for cohort in data["cohorts"]:
        busy = {day: [False] * SLOTS_PER_DAY for day in cohort["working_days"]}
        for s in scheduled:
            course = next((c for c in data["courses"] if c["id"] == s["course_id"]), None)
            if course is None or course["cohort_id"] != cohort["id"]:
                continue
            if s["day"] not in busy:
                continue
            for slot in range(s["start_slot"], s["end_slot"]):
                if 0 <= slot < SLOTS_PER_DAY:
                    busy[s["day"]][slot] = True
        for day, flags in busy.items():
            if True in flags:
                first = flags.index(True)
                last = SLOTS_PER_DAY - 1 - flags[::-1].index(True)
                total += sum(1 for slot in range(first, last + 1) if not flags[slot])
    return total


def check_timetable(data, scheduled):
    """Return a list of rule violations. An empty list means the timetable is valid."""
    problems = []
    courses = {c["id"]: c for c in data["courses"]}
    cohorts = {c["id"]: c for c in data["cohorts"]}
    rooms = {r["id"]: r for r in data["rooms"]}
    teachers = {t["id"]: t["name"] for t in data["teachers"]}
    attending = repeaters_attending(data)
    unavailability = data["teacher_unavailability"]

    rep_sets = []
    for r in data["repeaters"]:
        own = {c["id"] for c in data["courses"] if c["cohort_id"] == r["cohort_id"]}
        rep_sets.append((r, own | set(r["extra_courses"])))

    teacher_occ = {}
    room_occ = {}
    cohort_occ = {}
    repeater_occ = {}
    theory_days = {}
    lab_days = {}

    for s in scheduled:
        course = courses.get(s.get("course_id"))
        room = rooms.get(s.get("room_id"))
        if course is None:
            problems.append(f"Session refers to unknown course {s.get('course_id')}.")
            continue
        if room is None:
            problems.append(f"Session of {course['name']} refers to unknown room {s.get('room_id')}.")
            continue
        cohort = cohorts[course["cohort_id"]]
        kind = s.get("kind")
        if kind not in ("theory", "lab"):
            problems.append(f"Session of {course['name']} has unknown kind '{kind}'.")
            continue
        day, start, end = s.get("day"), s.get("start_slot"), s.get("end_slot")
        if day not in DAYS:
            problems.append(f"Session of {course['name']} has unknown day '{day}'.")
            continue
        expected_len = LAB_SLOTS if kind == "lab" else 1
        if not isinstance(start, int) or not isinstance(end, int):
            problems.append(f"Session of {course['name']} needs integer start_slot and end_slot.")
            continue
        if start < 0 or end > SLOTS_PER_DAY or end - start != expected_len:
            problems.append(
                f"{kind.capitalize()} session of {course['name']} on {day} must be "
                f"{expected_len} hour(s) within 08:30-17:30."
            )
            continue
        if day not in cohort["working_days"]:
            problems.append(
                f"Session of {course['name']} on {day} is not in the working days of {cohort['name']}."
            )
        expected_room_kind = "lab" if kind == "lab" else "class"
        if room["kind"] != expected_room_kind:
            problems.append(
                f"{kind.capitalize()} session of {course['name']} is in {room['kind']} room "
                f"{room['name']}, but needs a {expected_room_kind} room."
            )
        need = cohort["size"] + attending[course["id"]]
        if room["capacity"] < need:
            problems.append(
                f"Room {room['name']} capacity {room['capacity']} is less than {need} needed "
                f"for {course['name']} ({cohort['name']} plus repeaters)."
            )
        if is_blocked(unavailability, course["teacher_id"], day, start, expected_len):
            problems.append(
                f"Teacher {teachers[course['teacher_id']]} is unavailable for {course['name']} "
                f"at {_slot_label(day, start)}."
            )

        (theory_days if kind == "theory" else lab_days).setdefault(course["id"], []).append(day)

        for slot in range(start, end):
            teacher_occ.setdefault((course["teacher_id"], day, slot), []).append(course["name"])
            room_occ.setdefault((room["id"], day, slot), []).append(course["name"])
            cohort_occ.setdefault((cohort["id"], day, slot), []).append(course["name"])
            for r, rset in rep_sets:
                if course["id"] in rset:
                    repeater_occ.setdefault((r["id"], day, slot), []).append(course["name"])

    for (tid, day, slot), names in teacher_occ.items():
        if len(names) > 1:
            problems.append(
                f"Teacher {teachers[tid]} double-booked at {_slot_label(day, slot)}: {', '.join(names)}."
            )
    for (rid, day, slot), names in room_occ.items():
        if len(names) > 1:
            problems.append(
                f"Room {rooms[rid]['name']} double-booked at {_slot_label(day, slot)}: {', '.join(names)}."
            )
    for (cid, day, slot), names in cohort_occ.items():
        if len(names) > 1:
            problems.append(
                f"Cohort {cohorts[cid]['name']} double-booked at {_slot_label(day, slot)}: "
                f"{', '.join(names)}."
            )
    for (rid, day, slot), names in repeater_occ.items():
        if len(names) > 1:
            name = next(r["name"] for r, _ in rep_sets if r["id"] == rid)
            problems.append(
                f"Repeater {name} has overlapping classes at {_slot_label(day, slot)}: "
                f"{', '.join(names)}."
            )

    for course in data["courses"]:
        cid = course["id"]
        for kind, expected, days_map in (
            ("theory", course["theory_credits"], theory_days),
            ("lab", course["lab_credits"], lab_days),
        ):
            days = days_map.get(cid, [])
            if len(days) != expected:
                problems.append(
                    f"Course {course['name']} has {len(days)} {kind} session(s), expected {expected}."
                )
            seen = set()
            for day in days:
                if day in seen:
                    problems.append(
                        f"Course {course['name']} has more than one {kind} session on {day}."
                    )
                seen.add(day)

    return problems

from ortools.sat.python import cp_model

from app.common import (
    DAYS,
    LAB_SLOTS,
    SLOTS_PER_DAY,
    NoSolution,
    is_blocked,
    repeaters_attending,
)


def diagnose(data):
    """Find clear reasons why the data cannot produce a timetable."""
    reasons = []
    cohorts = {c["id"]: c for c in data["cohorts"]}
    attending = repeaters_attending(data)
    unavailability = data["teacher_unavailability"]

    hours_by_cohort = {c["id"]: 0 for c in data["cohorts"]}
    teacher_hours = {t["id"]: 0 for t in data["teachers"]}
    teacher_days = {t["id"]: set() for t in data["teachers"]}

    for course in data["courses"]:
        c = course
        cohort = cohorts[c["cohort_id"]]
        days = cohort["working_days"]
        need = cohort["size"] + attending[c["id"]]
        hours = c["theory_credits"] + LAB_SLOTS * c["lab_credits"]
        hours_by_cohort[cohort["id"]] += hours
        teacher_hours[c["teacher_id"]] += hours
        teacher_days[c["teacher_id"]].update(days)

        if c["theory_credits"] > len(days):
            reasons.append(
                f"Course {c['name']} needs {c['theory_credits']} theory days but cohort "
                f"{cohort['name']} works only {len(days)} days."
            )
        if c["lab_credits"] > len(days):
            reasons.append(
                f"Course {c['name']} needs {c['lab_credits']} lab days but cohort "
                f"{cohort['name']} works only {len(days)} days."
            )
        if c["theory_credits"] > 0:
            rooms = [
                r for r in data["rooms"] if r["kind"] == "class" and r["capacity"] >= need
            ]
            if not rooms:
                reasons.append(
                    f"Course {c['name']} needs a class room with capacity for {need} students; "
                    f"none is available."
                )
        if c["lab_credits"] > 0:
            rooms = [
                r for r in data["rooms"] if r["kind"] == "lab" and r["capacity"] >= need
            ]
            if not rooms:
                reasons.append(
                    f"Course {c['name']} needs a lab room with capacity for {need} students; "
                    f"none is available."
                )

        usable_theory_days = sum(
            1
            for d in days
            if any(
                not is_blocked(unavailability, c["teacher_id"], d, s, 1)
                for s in range(SLOTS_PER_DAY)
            )
        )
        if usable_theory_days < c["theory_credits"]:
            reasons.append(
                f"Teacher is unavailable too often to teach {c['theory_credits']} theory "
                f"sessions of {c['name']} in cohort {cohort['name']} "
                f"(only {usable_theory_days} usable day(s))."
            )
        usable_lab_days = sum(
            1
            for d in days
            if any(
                not is_blocked(unavailability, c["teacher_id"], d, s, LAB_SLOTS)
                for s in range(SLOTS_PER_DAY - LAB_SLOTS + 1)
            )
        )
        if usable_lab_days < c["lab_credits"]:
            reasons.append(
                f"Teacher is unavailable too often to teach {c['lab_credits']} lab blocks "
                f"of {c['name']} in cohort {cohort['name']} "
                f"(only {usable_lab_days} usable day(s))."
            )

    for cohort in data["cohorts"]:
        capacity = len(cohort["working_days"]) * SLOTS_PER_DAY
        if hours_by_cohort[cohort["id"]] > capacity:
            reasons.append(
                f"Cohort {cohort['name']} needs {hours_by_cohort[cohort['id']]} hours per week "
                f"but has only {capacity} hours in its working days."
            )

    for repeater in data["repeaters"]:
        cohort = cohorts[repeater["cohort_id"]]
        extra = sum(
            c["theory_credits"] + LAB_SLOTS * c["lab_credits"]
            for c in data["courses"]
            if c["id"] in repeater["extra_courses"]
        )
        total = hours_by_cohort[cohort["id"]] + extra
        capacity = len(cohort["working_days"]) * SLOTS_PER_DAY
        if total > capacity:
            reasons.append(
                f"Repeater {repeater['name']} needs {total} hours per week with extra courses "
                f"but has only {capacity} hours in the working days of cohort {cohort['name']}."
            )

    for tid, needed in teacher_hours.items():
        available = sum(
            1
            for d in DAYS
            if d in teacher_days[tid]
            for s in range(SLOTS_PER_DAY)
            if not is_blocked(unavailability, tid, d, s, 1)
        )
        if needed > available:
            name = next(t["name"] for t in data["teachers"] if t["id"] == tid)
            reasons.append(
                f"Teacher {name} needs {needed} hours per week but is available for only "
                f"{available} hours."
            )
    return reasons


def solve(data, time_limit_seconds=60):
    """Solve all cohorts together. Return sessions, gap count and solver status."""
    reasons = diagnose(data)
    if reasons:
        raise NoSolution("No timetable is possible:\n- " + "\n- ".join(reasons))

    courses = {c["id"]: c for c in data["courses"]}
    cohorts = {c["id"]: c for c in data["cohorts"]}
    attending = repeaters_attending(data)
    unavailability = data["teacher_unavailability"]

    sessions = []
    for c in data["courses"]:
        for i in range(c["theory_credits"]):
            sessions.append(
                {"key": (c["id"], "theory", i), "course_id": c["id"], "kind": "theory", "length": 1}
            )
        for i in range(c["lab_credits"]):
            sessions.append(
                {
                    "key": (c["id"], "lab", i),
                    "course_id": c["id"],
                    "kind": "lab",
                    "length": LAB_SLOTS,
                }
            )

    rep_sets = []
    for r in data["repeaters"]:
        own = {c["id"] for c in data["courses"] if c["cohort_id"] == r["cohort_id"]}
        rep_sets.append((r, own | set(r["extra_courses"])))

    model = cp_model.CpModel()
    y = {}
    by_session = [[] for _ in sessions]
    teacher_slot, room_slot, cohort_slot, repeater_slot, course_kind_day = (
        {} for _ in range(5)
    )

    for si, s in enumerate(sessions):
        course = courses[s["course_id"]]
        cohort = cohorts[course["cohort_id"]]
        need = cohort["size"] + attending[course["id"]]
        want_kind = "lab" if s["kind"] == "lab" else "class"
        rooms = [
            r["id"] for r in data["rooms"] if r["kind"] == want_kind and r["capacity"] >= need
        ]
        length = s["length"]
        for day in cohort["working_days"]:
            for start in range(SLOTS_PER_DAY - length + 1):
                if is_blocked(unavailability, course["teacher_id"], day, start, length):
                    continue
                for rid in rooms:
                    v = model.NewBoolVar(f"y{si}_{rid}_{day}_{start}")
                    y[(si, rid, day, start)] = v
                    by_session[si].append(v)
                    for slot in range(start, start + length):
                        teacher_slot.setdefault((course["teacher_id"], day, slot), []).append(v)
                        room_slot.setdefault((rid, day, slot), []).append(v)
                        cohort_slot.setdefault((course["cohort_id"], day, slot), []).append(v)
                        for r, rset in rep_sets:
                            if course["id"] in rset:
                                repeater_slot.setdefault((r["id"], day, slot), []).append(v)
                    course_kind_day.setdefault((course["id"], s["kind"], day), []).append(v)
        if not by_session[si]:
            raise NoSolution(
                f"No timetable is possible:\n- Course {course['name']} has no valid day, time "
                f"and room for a {s['kind']} session."
            )

    for si in range(len(sessions)):
        model.AddExactlyOne(by_session[si])
    for group in (teacher_slot, room_slot, cohort_slot, repeater_slot, course_kind_day):
        for items in group.values():
            model.AddAtMostOne(items)

    gap_terms = []
    for cohort in data["cohorts"]:
        for day in cohort["working_days"]:
            busy = []
            for slot in range(SLOTS_PER_DAY):
                b = model.NewBoolVar(f"busy{cohort['id']}_{day}_{slot}")
                model.Add(b == sum(cohort_slot.get((cohort["id"], day, slot), [])))
                busy.append(b)
            before, after = [], []
            for slot in range(SLOTS_PER_DAY):
                bf = model.NewBoolVar(f"before{cohort['id']}_{day}_{slot}")
                af = model.NewBoolVar(f"after{cohort['id']}_{day}_{slot}")
                if slot == 0:
                    model.Add(bf == 0)
                else:
                    model.AddMaxEquality(bf, busy[:slot])
                if slot == SLOTS_PER_DAY - 1:
                    model.Add(af == 0)
                else:
                    model.AddMaxEquality(af, busy[slot + 1 :])
                before.append(bf)
                after.append(af)
            for slot in range(SLOTS_PER_DAY):
                gap = model.NewBoolVar(f"gap{cohort['id']}_{day}_{slot}")
                model.Add(gap >= before[slot] + after[slot] + (1 - busy[slot]) - 2)
                gap_terms.append(gap)
    model.Minimize(sum(gap_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_seconds
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status == cp_model.INFEASIBLE:
            raise NoSolution(
                "No timetable is possible with the given rules and data. "
                "The rules conflict (day, room, teacher and repeater limits)."
            )
        raise NoSolution(f"No timetable found within the {time_limit_seconds} second limit.")

    result = []
    for (si, rid, day, start), var in y.items():
        if solver.Value(var):
            s = sessions[si]
            result.append(
                {
                    "course_id": s["course_id"],
                    "kind": s["kind"],
                    "day": day,
                    "start_slot": start,
                    "end_slot": start + s["length"],
                    "room_id": rid,
                }
            )
    result.sort(key=lambda x: (DAYS.index(x["day"]), x["start_slot"], x["course_id"]))
    return {
        "sessions": result,
        "gaps": int(round(solver.ObjectiveValue())),
        "status": "optimal" if status == cp_model.OPTIMAL else "feasible",
    }

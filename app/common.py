DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
SLOTS_PER_DAY = 9  # 08:30-09:30, ..., 16:30-17:30
LAB_SLOTS = 3  # one lab credit = one continuous 3-hour block
DAY_START_MIN = 8 * 60 + 30  # 08:30
DAY_END_MIN = 17 * 60 + 30  # 17:30


class DataError(Exception):
    """Seed data is missing or not valid."""


class NoSolution(Exception):
    """No timetable satisfies all rules."""


def slot_from_time(text):
    """Turn 'HH:MM' into a slot index. 08:30 -> 0, 17:30 -> 9 (end boundary)."""
    if not isinstance(text, str) or ":" not in text:
        raise ValueError(f"bad time {text!r}")
    hh, mm = text.split(":")
    minutes = int(hh) * 60 + int(mm)
    if minutes < DAY_START_MIN or minutes > DAY_END_MIN or (minutes - DAY_START_MIN) % 60 != 0:
        raise ValueError(f"time {text} is not on the hour between 08:30 and 17:30")
    return (minutes - DAY_START_MIN) // 60


def time_from_slot(slot):
    minutes = DAY_START_MIN + slot * 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def repeaters_attending(data):
    """Return course_id -> number of repeaters who must attend that course."""
    attending = {c["id"]: 0 for c in data["courses"]}
    for r in data["repeaters"]:
        for cid in r["extra_courses"]:
            attending[cid] += 1
    return attending


def is_blocked(unavailability, teacher_id, day, start, length):
    """True when [start, start+length) on day overlaps a teacher unavailability."""
    end = start + length
    for u in unavailability:
        if u["teacher_id"] == teacher_id and u["day"] == day:
            if start < u["end_slot"] and end > u["start_slot"]:
                return True
    return False

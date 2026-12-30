import argparse
import sys

from app.clash_checker import check_timetable
from app.common import DAYS, NoSolution, DataError, time_from_slot
from app.db import init_db, make_engine, new_session
from app.models import ScheduledSession, TimetableRun
from app.seed import fetch_data, load_seed, store_seed
from app.solver import solve


def save_run(session, result, time_limit_seconds, message=None):
    run = TimetableRun(
        status=result["status"] if result else "infeasible",
        gaps=result["gaps"] if result else None,
        time_limit_seconds=time_limit_seconds,
        message=message,
    )
    session.add(run)
    session.flush()
    if result:
        for s in result["sessions"]:
            session.add(
                ScheduledSession(
                    run_id=run.id,
                    course_id=s["course_id"],
                    kind=s["kind"],
                    day=s["day"],
                    start_slot=s["start_slot"],
                    end_slot=s["end_slot"],
                    room_id=s["room_id"],
                )
            )
    session.commit()
    return run


def print_timetable(data, result):
    courses = {c["id"]: c for c in data["courses"]}
    rooms = {r["id"]: r for r in data["rooms"]}
    print(f"Status: {result['status']}, total gaps: {result['gaps']} hour(s)")
    for cohort in data["cohorts"]:
        days = [d for d in DAYS if d in cohort["working_days"]]
        cells = {}
        for s in result["sessions"]:
            course = courses[s["course_id"]]
            if course["cohort_id"] != cohort["id"]:
                continue
            label = f"{course['name']} {s['kind'][0].upper()} {rooms[s['room_id']]['name']}"
            cells[(s["day"], s["start_slot"])] = label
            for slot in range(s["start_slot"] + 1, s["end_slot"]):
                cells[(s["day"], slot)] = "   ..."
        width = max([len("08:30-09:30")] + [len(v) for v in cells.values()]) + 2
        print(f"\n== {cohort['name']} ({cohort['size']} students) ==")
        print("Time".ljust(width) + "".join(d.ljust(width) for d in days))
        for slot in range(9):
            row = f"{time_from_slot(slot)}-{time_from_slot(slot + 1)}".ljust(width)
            row += "".join(cells.get((d, slot), "").ljust(width) for d in days)
            print(row)


def cmd_load(args):
    engine = make_engine(args.db)
    init_db(engine)
    session = new_session(engine)
    try:
        raw = load_seed(args.seed)
        counts = store_seed(session, raw)
    except DataError as exc:
        print(f"Data error: {exc}", file=sys.stderr)
        return 1
    finally:
        session.close()
    print("Seed loaded: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


def cmd_generate(args):
    engine = make_engine(args.db)
    init_db(engine)
    session = new_session(engine)
    try:
        try:
            if args.seed is not None:
                raw = load_seed(args.seed)
                store_seed(session, raw)
            data = fetch_data(session)
        except DataError as exc:
            print(f"Data error: {exc}", file=sys.stderr)
            return 1
        if not data["courses"] or not data["cohorts"] or not data["rooms"]:
            print(
                "Data error: the database has no timetable data. "
                "Run 'load' first or pass --seed.",
                file=sys.stderr,
            )
            return 1
        try:
            result = solve(data, time_limit_seconds=args.time_limit)
        except NoSolution as exc:
            save_run(session, None, args.time_limit, message=str(exc))
            print(str(exc), file=sys.stderr)
            return 1
        problems = check_timetable(data, result["sessions"])
        if problems:
            save_run(session, None, args.time_limit, message="Checker failed: " + "; ".join(problems))
            print("Clash checker rejected the solution:", file=sys.stderr)
            for p in problems:
                print(f"- {p}", file=sys.stderr)
            return 1
        run = save_run(session, result, args.time_limit)
        print(f"Timetable run #{run.id} saved.")
        print_timetable(data, result)
        return 0
    finally:
        session.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="University timetable: database and solver (stage 1)")
    sub = parser.add_subparsers(dest="command", required=True)

    load = sub.add_parser("load", help="validate seed.json and load it into the database")
    load.add_argument("--seed", default="seed.json")
    load.add_argument("--db", default=None, help="database URL (default: DATABASE_URL env)")
    load.set_defaults(func=cmd_load)

    gen = sub.add_parser("generate", help="solve the loaded data and print the timetable")
    gen.add_argument(
        "--seed",
        default=None,
        help="reload this seed file before solving (default: use the data already loaded)",
    )
    gen.add_argument("--db", default=None, help="database URL (default: DATABASE_URL env)")
    gen.add_argument("--time-limit", type=int, default=60, help="solver time limit in seconds")
    gen.set_defaults(func=cmd_generate)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

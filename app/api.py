"""FastAPI endpoints for stage 2: upload, check, generate, view, publish, export."""
import csv
import io
import json
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import ensure_sample_users, hash_password, make_token, read_token
from app.chatbot import ChatService
from app.cli import save_run
from app.clash_checker import check_timetable
from app.common import DAYS, SLOTS_PER_DAY, DataError, NoSolution, time_from_slot
from app.db import init_db, make_engine, new_session
from app.models import ScheduledSession, TimetableRun, User
from app.seed import fetch_data, store_seed, validate_seed
from app.solver import diagnose, solve


class LoginBody(BaseModel):
    username: str
    password: str


class GenerateBody(BaseModel):
    time_limit_seconds: int = 60


class ChatBody(BaseModel):
    message: str
    history: list[dict] = []


def _user_json(user):
    return {
        "username": user.username,
        "role": user.role,
        "teacher": user.teacher_name,
        "cohort": user.cohort_name,
        "repeater": user.repeater_name,
    }


def _iso(value):
    return value.isoformat() if value else None


def create_app(engine=None):
    engine = engine or make_engine()
    init_db(engine)
    session = new_session(engine)
    try:
        ensure_sample_users(session)
    finally:
        session.close()

    app = FastAPI(title="Smart Timetable", version="2.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.engine = engine
    app.state.chat = ChatService(engine)

    def get_db():
        session = new_session(engine)
        try:
            yield session
        finally:
            session.close()

    def current_user(
        authorization: str | None = Header(default=None),
        session: Session = Depends(get_db),
    ) -> User:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=401, detail="Login required.")
        username = read_token(authorization.split(" ", 1)[1].strip())
        user = session.query(User).filter_by(username=username).first() if username else None
        if user is None:
            raise HTTPException(
                status_code=401, detail="Login token is not valid. Please log in again."
            )
        return user

    def admin_only(user: User = Depends(current_user)) -> User:
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Only the admin can do this.")
        return user

    # --- helpers -----------------------------------------------------------

    def import_problems(data):
        problems = []
        if not data["courses"] or not data["cohorts"] or not data["rooms"]:
            problems.append("The database has no timetable data. Upload a seed file first.")
        return problems

    def stored_sessions(session, run_id):
        rows = (
            session.query(ScheduledSession)
            .filter_by(run_id=run_id)
            .order_by(ScheduledSession.id)
            .all()
        )
        return [
            {
                "course_id": s.course_id,
                "kind": s.kind,
                "day": s.day,
                "start_slot": s.start_slot,
                "end_slot": s.end_slot,
                "room_id": s.room_id,
            }
            for s in rows
        ]

    def run_json(session, run):
        count = session.query(ScheduledSession).filter_by(run_id=run.id).count()
        return {
            "id": run.id,
            "status": run.status,
            "gaps": run.gaps,
            "created_at": _iso(run.created_at),
            "published": bool(run.published),
            "published_at": _iso(run.published_at),
            "message": run.message,
            "sessions": count,
        }

    def build_view(session, run, user):
        data = fetch_data(session)
        courses = {c["id"]: c for c in data["courses"]}
        cohorts = {c["id"]: c for c in data["cohorts"]}
        rooms = {r["id"]: r for r in data["rooms"]}
        teachers = {t["id"]: t["name"] for t in data["teachers"]}

        allowed = None
        extra_ids = set()
        days = list(DAYS)
        title = "All cohorts"
        repeater_info = None

        if user.role == "teacher":
            tid = next(
                (t["id"] for t in data["teachers"] if t["name"] == user.teacher_name), None
            )
            allowed = {c["id"] for c in data["courses"] if c["teacher_id"] == tid}
            used_days = set()
            for c in data["courses"]:
                if c["id"] in allowed:
                    used_days.update(cohorts[c["cohort_id"]]["working_days"])
            days = [d for d in DAYS if d in used_days]
            title = user.teacher_name or user.username
        elif user.role == "student":
            cohort = next((c for c in data["cohorts"] if c["name"] == user.cohort_name), None)
            if cohort is None:
                allowed = set()
                days = []
                title = user.cohort_name or user.username
            else:
                allowed = {c["id"] for c in data["courses"] if c["cohort_id"] == cohort["id"]}
                title = cohort["name"]
                days = [d for d in DAYS if d in cohort["working_days"]]
                if user.repeater_name:
                    rep = next(
                        (
                            r
                            for r in data["repeaters"]
                            if r["name"] == user.repeater_name and r["cohort_id"] == cohort["id"]
                        ),
                        None,
                    )
                    if rep is not None:
                        extra_ids = set(rep["extra_courses"])
                        allowed |= extra_ids
                        # Extra courses can be on days when the repeater's own
                        # cohort does not work, so show those days too.
                        used_days = set(cohort["working_days"])
                        for cid in extra_ids:
                            if cid in courses:
                                extra_cohort = cohorts.get(courses[cid]["cohort_id"])
                                if extra_cohort:
                                    used_days.update(extra_cohort["working_days"])
                        days = [d for d in DAYS if d in used_days]
                        repeater_info = {
                            "name": rep["name"],
                            "extra_courses": [
                                courses[cid]["name"] for cid in rep["extra_courses"] if cid in courses
                            ],
                        }

        result = []
        for s in stored_sessions(session, run.id):
            if allowed is not None and s["course_id"] not in allowed:
                continue
            course = courses.get(s["course_id"])
            room = rooms.get(s["room_id"])
            if course is None or room is None:
                continue
            cohort = cohorts.get(course["cohort_id"])
            if user.role != "admin" and s["day"] not in days:
                continue
            # A repeater's own cohort classes stay inside the cohort's working days;
            # extra courses are already filtered by "allowed" and their own days.
            result.append(
                {
                    "course_id": course["id"],
                    "course": course["name"],
                    "kind": s["kind"],
                    "cohort": cohort["name"] if cohort else "",
                    "teacher": teachers.get(course["teacher_id"], ""),
                    "room": room["name"],
                    "day": s["day"],
                    "start_slot": s["start_slot"],
                    "end_slot": s["end_slot"],
                    "start": time_from_slot(s["start_slot"]),
                    "end": time_from_slot(s["end_slot"]),
                    "extra": user.role == "student" and s["course_id"] in extra_ids,
                }
            )
        day_order = {d: i for i, d in enumerate(DAYS)}
        result.sort(
            key=lambda x: (day_order[x["day"]], x["start_slot"], x["course"], x["cohort"])
        )
        return {
            "run": {
                "id": run.id,
                "status": run.status,
                "gaps": run.gaps,
                "created_at": _iso(run.created_at),
                "published": bool(run.published),
                "published_at": _iso(run.published_at),
            },
            "view": user.role,
            "title": title,
            "days": days,
            "slots": [
                {"start": time_from_slot(i), "end": time_from_slot(i + 1)}
                for i in range(SLOTS_PER_DAY)
            ],
            "sessions": result,
            "repeater": repeater_info,
        }

    def get_run(session, run_id, user=None, admin_required=False):
        run = session.query(TimetableRun).filter_by(id=run_id).first()
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} was not found.")
        if admin_required and user is not None and user.role != "admin":
            raise HTTPException(status_code=403, detail="Only the admin can do this.")
        if not admin_required and user is not None and user.role != "admin" and not run.published:
            raise HTTPException(status_code=404, detail="Published timetable not found.")
        return run

    # --- routes ------------------------------------------------------------

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/login")
    def login(body: LoginBody, session: Session = Depends(get_db)):
        user = session.query(User).filter_by(username=body.username.strip()).first()
        if user is None or user.password_hash != hash_password(user.username, body.password):
            raise HTTPException(status_code=401, detail="Wrong username or password.")
        return {"token": make_token(user.username), "user": _user_json(user)}

    @app.get("/api/me")
    def me(user: User = Depends(current_user)):
        return _user_json(user)

    @app.post("/api/upload")
    async def upload(
        file: UploadFile = File(...),
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        raw_bytes = await file.read()
        try:
            raw = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=400, detail={"message": "The seed file is not valid JSON.", "problems": [str(exc)]}
            )
        problems = validate_seed(raw)
        if problems:
            raise HTTPException(
                status_code=400,
                detail={"message": "The seed file is not valid. Nothing was saved.", "problems": problems},
            )
        try:
            counts = store_seed(session, raw)
        except DataError as exc:
            raise HTTPException(status_code=400, detail={"message": str(exc), "problems": []})
        data = fetch_data(session)
        reasons = diagnose(data)
        return {
            "message": "Seed data loaded from the uploaded file.",
            "filename": file.filename,
            "counts": counts,
            "solvable": len(reasons) == 0,
            "reasons": reasons,
        }

    @app.get("/api/check")
    def check_data(
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        data = fetch_data(session)
        problems = import_problems(data)
        reasons = [] if problems else diagnose(data)
        counts = {
            "rooms": len(data["rooms"]),
            "teachers": len(data["teachers"]),
            "cohorts": len(data["cohorts"]),
            "courses": len(data["courses"]),
            "repeaters": len(data["repeaters"]),
            "teacher_unavailability": len(data["teacher_unavailability"]),
        }
        return {
            "valid": len(problems) == 0 and len(reasons) == 0,
            "problems": problems,
            "reasons": reasons,
            "counts": counts,
        }

    @app.post("/api/generate")
    def generate(
        body: GenerateBody | None = None,
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        limit = (body.time_limit_seconds if body else 60)
        limit = max(1, min(limit, 600))
        # Always use the data in the database. Never load a seed file here.
        data = fetch_data(session)
        problems = import_problems(data)
        if problems:
            raise HTTPException(status_code=400, detail={"message": problems[0], "problems": problems})
        try:
            result = solve(data, time_limit_seconds=limit)
        except NoSolution as exc:
            run = save_run(session, None, limit, message=str(exc))
            return {
                "run_id": run.id,
                "status": "infeasible",
                "gaps": None,
                "published": False,
                "message": str(exc),
            }
        clash = check_timetable(data, result["sessions"])
        if clash:
            message = "The clash checker rejected the solution:\n- " + "\n- ".join(clash)
            run = save_run(session, None, limit, message=message)
            return {
                "run_id": run.id,
                "status": "infeasible",
                "gaps": None,
                "published": False,
                "message": message,
            }
        run = save_run(session, result, limit)
        return {
            "run_id": run.id,
            "status": result["status"],
            "gaps": result["gaps"],
            "published": False,
            "message": None,
        }

    @app.get("/api/runs")
    def list_runs(user: User = Depends(admin_only), session: Session = Depends(get_db)):
        runs = session.query(TimetableRun).order_by(TimetableRun.id.desc()).all()
        return {"runs": [run_json(session, run) for run in runs]}

    @app.get("/api/runs/{run_id}")
    def get_run_detail(
        run_id: int,
        user: User = Depends(current_user),
        session: Session = Depends(get_db),
    ):
        run = session.query(TimetableRun).filter_by(id=run_id).first()
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} was not found.")
        if user.role != "admin" and not run.published:
            raise HTTPException(status_code=404, detail="Published timetable not found.")
        return build_view(session, run, user)

    @app.post("/api/runs/{run_id}/publish")
    def publish(
        run_id: int,
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        run = get_run(session, run_id)
        if run.status not in ("optimal", "feasible"):
            raise HTTPException(
                status_code=400,
                detail="This draft has no valid timetable, so it cannot be published.",
            )
        data = fetch_data(session)
        problems = import_problems(data)
        sessions = stored_sessions(session, run.id)
        if problems or not sessions:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "The draft has no sessions. It cannot be published.",
                    "problems": problems,
                },
            )
        clash = check_timetable(data, sessions)
        if clash:
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "The clash checker rejected this draft. It cannot be published.",
                    "problems": clash,
                },
            )
        now = datetime.now(timezone.utc)
        session.query(TimetableRun).filter(
            TimetableRun.id != run.id, TimetableRun.published.is_(True)
        ).update({"published": False, "published_at": None})
        run.published = True
        run.published_at = now
        session.commit()
        return {"message": f"Run {run.id} is published.", "run": run_json(session, run)}

    @app.get("/api/timetable")
    def published_timetable(
        user: User = Depends(current_user),
        session: Session = Depends(get_db),
    ):
        run = (
            session.query(TimetableRun)
            .filter(TimetableRun.published.is_(True))
            .order_by(TimetableRun.id.desc())
            .first()
        )
        if run is None:
            raise HTTPException(status_code=404, detail="No timetable is published yet.")
        return build_view(session, run, user)

    # --- admin chatbot (stage 3) -------------------------------------------

    @app.get("/api/chat/status")
    def chat_status(user: User = Depends(admin_only)):
        return app.state.chat.ollama_status()

    @app.post("/api/chat")
    def chat(
        body: ChatBody,
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        result = app.state.chat.chat(body.history, body.message)
        result["pending_seed"] = app.state.chat.pending_view()
        return result

    @app.get("/api/chat/seed")
    def chat_pending_seed(user: User = Depends(admin_only)):
        return {"pending_seed": app.state.chat.pending_view()}

    @app.post("/api/chat/seed/confirm")
    def chat_confirm_seed(
        user: User = Depends(admin_only),
        session: Session = Depends(get_db),
    ):
        result, error = app.state.chat.confirm_pending(session)
        if error:
            raise HTTPException(status_code=400, detail=error)
        result["message"] = "Seed data loaded from the reviewed draft."
        return result

    @app.post("/api/chat/seed/discard")
    def chat_discard_seed(user: User = Depends(admin_only)):
        app.state.chat.discard_pending()
        return {"message": "Seed draft discarded. Nothing was changed."}

    @app.get("/api/runs/{run_id}/export.csv")
    def export_csv(
        run_id: int,
        user: User = Depends(current_user),
        session: Session = Depends(get_db),
    ):
        run = session.query(TimetableRun).filter_by(id=run_id).first()
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id} was not found.")
        if user.role != "admin" and not run.published:
            raise HTTPException(status_code=404, detail="Published timetable not found.")
        view = build_view(session, run, user)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Day", "Start", "End", "Cohort", "Course", "Kind", "Teacher", "Room"])
        for s in view["sessions"]:
            writer.writerow(
                [
                    s["day"],
                    s["start"],
                    s["end"],
                    s["cohort"],
                    s["course"] + (" (extra)" if s["extra"] else ""),
                    s["kind"],
                    s["teacher"],
                    s["room"],
                ]
            )
        return Response(
            content=out.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="timetable-run-{run.id}.csv"'},
        )

    return app


# Start with: uvicorn app.api:create_app --factory --port 8000

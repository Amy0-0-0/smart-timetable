"""Stage 3: admin chatbot using Ollama (Llama 3.1) with tool calling.

The model talks to the app only through tools defined here:
- check_data            read the stored data and report problems
- generate_draft        run the solver and save a draft (never publishes)
- show_timetable        show a saved run as a text timetable
- explain_failure       explain why generation failed
- prepare_seed_draft    turn a pasted course list into a seed preview

The model never assigns classes, invents data, runs SQL or publishes.
Loading a seed needs the admin to confirm it through a separate endpoint.
"""
import json
import os
import re

import httpx

from app.cli import save_run
from app.clash_checker import check_timetable
from app.common import DAYS, SLOTS_PER_DAY, NoSolution, time_from_slot
from app.db import new_session
from app.models import ScheduledSession, TimetableRun
from app.seed import fetch_data, store_seed, validate_seed
from app.solver import diagnose, solve

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "llama3.1"

SYSTEM_PROMPT = """You are the admin assistant of Smart Timetable.
You help the admin prepare data and timetables. You must follow these rules:
1. Use tools to get facts. Never guess or invent data.
2. Never assign classes, days, times or rooms yourself. Only the solver makes a timetable.
3. Ask the admin for any missing information. Do not fill it in with guesses.
4. Never run SQL. Never publish a timetable. Never try to load seed data yourself.
   To load a seed draft, tell the admin to review it and press the Load button.
5. If the admin pastes a course list, use prepare_seed_draft with the exact text.
   Then show the result and ask for anything that is missing.
6. If generation fails, use explain_failure and explain the reasons in simple words.
7. When the admin asks you to show a timetable, call show_timetable and include the
   full text it returns in your reply. When the admin asks to generate a draft and
   show the timetable, call generate_draft first, then call show_timetable.
Answer in short, plain sentences."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_data",
            "description": (
                "Check the timetable data stored in the database. Reports missing data, "
                "validation problems and reasons why a timetable is impossible."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_draft",
            "description": (
                "Run the timetable solver on the stored data and save the result as a draft. "
                "Never publishes. After a successful draft, call show_timetable to show it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "time_limit_seconds": {
                        "type": "integer",
                        "description": "Solver time limit in seconds (1 to 600). Default 60.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "show_timetable",
            "description": (
                "Show a saved timetable run as a text timetable for each cohort. "
                "Include the returned text in your reply."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "run_id": {
                        "type": "integer",
                        "description": "Run id to show. Leave out to show the latest run.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "explain_failure",
            "description": "Explain why the last generation failed and why the current data cannot be solved.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prepare_seed_draft",
            "description": (
                "Turn a pasted course list into a seed file draft for review. "
                "Does not save anything to the database. Pass the text exactly as pasted."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "pasted_text": {
                        "type": "string",
                        "description": "The course list text from the admin.",
                    }
                },
                "required": ["pasted_text"],
            },
        },
    },
]


def _parse_int(text):
    text = str(text).strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return None


def _parse_days(text):
    names = {d.lower(): d for d in DAYS}
    mapping = {
        "monday": "Mon", "tuesday": "Tue", "wednesday": "Wed",
        "thursday": "Thu", "friday": "Fri", "saturday": "Sat",
    }
    out = []
    for part in re.split(r"[\s,]+", text.strip()):
        if not part:
            continue
        key = part.lower()
        if key in names:
            out.append(names[key])
        elif key in mapping:
            out.append(mapping[key])
        else:
            out.append(part)  # keep as typed; validation will report it
    return out


def parse_course_list(text):
    """Parse pasted text into a seed draft. Never guess or fill missing values.

    Supported lines (one per line):
      Room: NAME, CAPACITY, class|lab
      Cohort: NAME, SIZE, MON TUE ...
      Teacher: NAME
      Course: NAME, COHORT, TEACHER, THEORY, LAB
    A plain line with 5 comma-separated values is read as a Course line.
    """
    seed = {
        "rooms": [],
        "teachers": [],
        "cohorts": [],
        "courses": [],
        "repeaters": [],
        "teacher_unavailability": [],
    }
    missing = []
    unparsed = []
    if not isinstance(text, str) or not text.strip():
        return seed, ["Paste the course list first."], []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        label = None
        body = line
        match = re.match(r"^(room|cohort|teacher|course|repeater|unavailability)\s*:\s*(.*)$", line, re.I)
        if match:
            label = match.group(1).lower()
            body = match.group(2).strip()
        parts = [p.strip() for p in body.split(",")]

        if label == "room" or (label is None and False):
            if len(parts) < 3 or _parse_int(parts[1]) is None or parts[2] not in ("class", "lab"):
                missing.append(
                    f"Room line '{line}' needs: Room: NAME, CAPACITY, class|lab"
                )
                continue
            seed["rooms"].append({"name": parts[0], "capacity": _parse_int(parts[1]), "kind": parts[2]})
        elif label == "teacher":
            if not body:
                missing.append(f"Teacher line '{line}' has no name.")
                continue
            seed["teachers"].append({"name": parts[0]})
        elif label == "cohort":
            if len(parts) < 3 or _parse_int(parts[1]) is None:
                missing.append(
                    f"Cohort line '{line}' needs: Cohort: NAME, SIZE, DAY1 DAY2 ..."
                )
                continue
            seed["cohorts"].append(
                {
                    "name": parts[0],
                    "size": _parse_int(parts[1]),
                    "working_days": _parse_days(",".join(parts[2:])),
                }
            )
        elif label == "repeater":
            missing.append(
                f"Repeater line '{line}' is not supported here. Add repeaters in the seed file review."
            )
        elif label == "unavailability":
            missing.append(
                f"Unavailability line '{line}' is not supported here. Add it in the seed file review."
            )
        elif label == "course" or (label is None and len(parts) == 5):
            if len(parts) < 5 or _parse_int(parts[3]) is None or _parse_int(parts[4]) is None:
                missing.append(
                    f"Course line '{line}' needs: Course: NAME, COHORT, TEACHER, THEORY, LAB"
                )
                continue
            seed["courses"].append(
                {
                    "name": parts[0],
                    "cohort": parts[1],
                    "teacher": parts[2],
                    "theory_credits": _parse_int(parts[3]),
                    "lab_credits": _parse_int(parts[4]),
                }
            )
        else:
            unparsed.append(line)

    if not seed["rooms"]:
        missing.append("Rooms are missing. Add lines like: Room: C101, 50, class")
    if not seed["cohorts"]:
        missing.append(
            "Cohorts are missing. Add lines like: Cohort: CS-1, 30, Mon Tue Wed Thu Fri"
        )
    if not seed["teachers"]:
        missing.append("Teachers are missing. Add lines like: Teacher: Dr. Ahmed")
    if not seed["courses"]:
        missing.append(
            "Courses are missing. Add lines like: Course: Algorithms, CS-1, Dr. Ahmed, 2, 1"
        )
    if seed["teachers"] and seed["courses"]:
        known = {t["name"] for t in seed["teachers"]}
        for course in seed["courses"]:
            if course["teacher"] not in known:
                missing.append(
                    f"Teacher '{course['teacher']}' for course '{course['name']}' is not in the "
                    f"teacher list. Add the teacher or fix the name."
                )
    if seed["cohorts"] and seed["courses"]:
        known = {c["name"] for c in seed["cohorts"]}
        for course in seed["courses"]:
            if course["cohort"] not in known:
                missing.append(
                    f"Cohort '{course['cohort']}' for course '{course['name']}' is not in the "
                    f"cohort list. Add the cohort or fix the name."
                )
    if unparsed:
        missing.append(
            "These lines were not understood and were not used: "
            + " | ".join(unparsed)
            + ". Use lines like: Course: NAME, COHORT, TEACHER, THEORY, LAB"
        )
    return seed, missing, unparsed


def format_timetable(data, sessions):
    """Build a plain text timetable for each cohort from stored sessions."""
    courses = {c["id"]: c for c in data["courses"]}
    rooms = {r["id"]: r for r in data["rooms"]}
    lines = []
    for cohort in data["cohorts"]:
        days = [d for d in DAYS if d in cohort["working_days"]]
        if not days:
            continue
        cells = {}
        for s in sessions:
            course = courses.get(s["course_id"])
            if course is None or course["cohort_id"] != cohort["id"]:
                continue
            room = rooms.get(s["room_id"])
            room_name = room["name"] if room else "?"
            label = f"{course['name']} {s['kind'][0].upper()} {room_name}"
            cells[(s["day"], s["start_slot"])] = label
            for slot in range(s["start_slot"] + 1, s["end_slot"]):
                cells[(s["day"], slot)] = "..."
        width = max([len("08:30-09:30")] + [len(v) for v in cells.values()]) + 2
        lines.append(f"== {cohort['name']} ({cohort['size']} students) ==")
        lines.append("Time".ljust(width) + "".join(d.ljust(width) for d in days))
        for slot in range(SLOTS_PER_DAY):
            row = f"{time_from_slot(slot)}-{time_from_slot(slot + 1)}".ljust(width)
            row += "".join(cells.get((d, slot), "").ljust(width) for d in days)
            lines.append(row.rstrip())
        lines.append("")
    return "\n".join(lines).strip()


def _coerce_arguments(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return value if isinstance(value, dict) else {}
    return {}


class ChatService:
    def __init__(self, engine, ollama_url=None, model=None, timeout=None):
        self.engine = engine
        self.ollama_url = (ollama_url or os.environ.get("OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
        self.model = model or os.environ.get("OLLAMA_MODEL") or DEFAULT_MODEL
        try:
            self.timeout = float(timeout or os.environ.get("OLLAMA_TIMEOUT") or 600)
        except ValueError:
            self.timeout = 600.0
        self.pending_seed = None  # one pending draft for review

    # --- Ollama ------------------------------------------------------------

    def ollama_status(self):
        try:
            r = httpx.get(self.ollama_url + "/api/tags", timeout=3.0)
            r.raise_for_status()
            models = [m.get("name", "") for m in r.json().get("models", [])]
        except Exception as exc:
            return {
                "available": False,
                "model": self.model,
                "reason": f"Ollama is not reachable at {self.ollama_url}: {exc}",
            }
        base = self.model.split(":")[0]
        names = [m.split(":")[0] for m in models]
        if base not in names and self.model not in models:
            return {
                "available": False,
                "model": self.model,
                "reason": f"Ollama is running but the model '{self.model}' is not installed.",
            }
        return {"available": True, "model": self.model, "reason": None}

    def _call_ollama(self, messages, tools):
        r = httpx.post(
            self.ollama_url + "/api/chat",
            json={
                "model": self.model,
                "messages": messages,
                "tools": tools,
                "stream": False,
            },
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json().get("message", {})

    # --- tools -------------------------------------------------------------

    def _tool_check_data(self, args, session):
        data = fetch_data(session)
        problems = []
        if not data["courses"] or not data["cohorts"] or not data["rooms"]:
            problems.append("The database has no timetable data. Upload a seed file first.")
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
            "valid": not problems and not reasons,
            "problems": problems,
            "reasons": reasons,
            "counts": counts,
        }

    def _tool_generate_draft(self, args, session):
        limit = args.get("time_limit_seconds", 60)
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 60
        limit = max(1, min(limit, 600))
        data = fetch_data(session)
        if not data["courses"] or not data["cohorts"] or not data["rooms"]:
            return {
                "status": "no_data",
                "message": "The database has no timetable data. Upload a seed file first.",
            }
        try:
            result = solve(data, time_limit_seconds=limit)
        except NoSolution as exc:
            run = save_run(session, None, limit, message=str(exc))
            return {
                "status": "infeasible",
                "run_id": run.id,
                "published": False,
                "message": str(exc),
            }
        clash = check_timetable(data, result["sessions"])
        if clash:
            message = "The clash checker rejected the solution:\n- " + "\n- ".join(clash)
            run = save_run(session, None, limit, message=message)
            return {
                "status": "infeasible",
                "run_id": run.id,
                "published": False,
                "message": message,
            }
        run = save_run(session, result, limit)
        return {
            "status": result["status"],
            "run_id": run.id,
            "gaps": result["gaps"],
            "published": False,
            "message": "Draft saved. It is not published.",
        }

    def _tool_show_timetable(self, args, session):
        run_id = args.get("run_id")
        query = session.query(TimetableRun)
        if run_id is not None:
            try:
                run_id = int(run_id)
            except (TypeError, ValueError):
                return {"error": "run_id must be a number."}
            run = query.filter_by(id=run_id).first()
            if run is None:
                return {"error": f"Run {run_id} was not found."}
        else:
            run = query.order_by(TimetableRun.id.desc()).first()
            if run is None:
                return {
                    "message": "No timetable run exists yet. Generate a draft first.",
                    "text": "",
                }
        if run.status not in ("optimal", "feasible"):
            return {
                "run_id": run.id,
                "status": run.status,
                "message": f"Run {run.id} has no timetable because generation failed.",
                "text": "",
            }
        data = fetch_data(session)
        rows = (
            session.query(ScheduledSession)
            .filter_by(run_id=run.id)
            .order_by(ScheduledSession.id)
            .all()
        )
        sessions = [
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
        return {
            "run_id": run.id,
            "status": run.status,
            "gaps": run.gaps,
            "published": bool(run.published),
            "text": format_timetable(data, sessions),
        }

    def _tool_explain_failure(self, args, session):
        data = fetch_data(session)
        reasons = []
        if not data["courses"] or not data["cohorts"] or not data["rooms"]:
            reasons.append("The database has no timetable data. Upload a seed file first.")
        else:
            reasons = diagnose(data)
        last_run = session.query(TimetableRun).order_by(TimetableRun.id.desc()).first()
        last_message = None
        if last_run is not None and last_run.status == "infeasible":
            last_message = last_run.message
        return {
            "last_run_id": last_run.id if last_run else None,
            "last_run_status": last_run.status if last_run else None,
            "last_failure_message": last_message,
            "current_data_reasons": reasons,
            "explanation": (
                "No specific cause was found in the data. The last run may have hit the time limit."
                if not reasons and not last_message
                else "See the listed reasons."
            ),
        }

    def _tool_prepare_seed_draft(self, args, session):
        text = args.get("pasted_text", "")
        seed, missing, unparsed = parse_course_list(text)
        problems = validate_seed(seed)
        valid = len(problems) == 0
        self.pending_seed = {
            "seed": seed,
            "problems": problems,
            "missing": missing,
            "valid": valid,
        }
        return {
            "saved": False,
            "valid": valid,
            "seed": seed,
            "validation_problems": problems,
            "missing_information": missing,
            "unparsed_lines": unparsed,
            "next_step": (
                "The draft is valid. Show it to the admin and ask the admin to press Load to save it."
                if valid
                else "Tell the admin what is missing and ask for it. Nothing was saved."
            ),
        }

    def run_tool(self, name, args):
        session = new_session(self.engine)
        try:
            tools = {
                "check_data": self._tool_check_data,
                "generate_draft": self._tool_generate_draft,
                "show_timetable": self._tool_show_timetable,
                "explain_failure": self._tool_explain_failure,
                "prepare_seed_draft": self._tool_prepare_seed_draft,
            }
            if name not in tools:
                return {"error": f"Unknown tool '{name}'. No other action is allowed."}
            return tools[name](args, session)
        finally:
            session.close()

    # --- confirmation ------------------------------------------------------

    def pending_view(self):
        return self.pending_seed

    def confirm_pending(self, session):
        if self.pending_seed is None:
            return None, "There is no seed draft to load."
        seed = self.pending_seed["seed"]
        problems = validate_seed(seed)
        if problems:
            return None, "The seed draft is not valid: " + "; ".join(problems)
        counts = store_seed(session, seed)
        self.pending_seed = None
        data = fetch_data(session)
        reasons = diagnose(data)
        return {"counts": counts, "solvable": len(reasons) == 0, "reasons": reasons}, None

    def discard_pending(self):
        self.pending_seed = None

    # --- chat --------------------------------------------------------------

    def chat(self, history, message):
        status = self.ollama_status()
        if not status["available"]:
            return {
                "reply": (
                    "The assistant is offline. " + (status["reason"] or "Ollama is not reachable.")
                    + " The rest of the app still works. Use the buttons above to upload, check "
                    "and generate."
                ),
                "ollama": False,
                "pending_seed": self.pending_seed,
            }
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        for item in history or []:
            role = item.get("role")
            content = item.get("content")
            if role in ("user", "assistant") and isinstance(content, str):
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": message})

        extras = {}
        try:
            for _ in range(6):
                reply = self._call_ollama(messages, TOOLS)
                tool_calls = reply.get("tool_calls") or []
                if not tool_calls:
                    return {
                        "reply": reply.get("content") or "",
                        "ollama": True,
                        "pending_seed": self.pending_seed,
                        **extras,
                    }
                messages.append(reply)
                for call in tool_calls:
                    fn = call.get("function") or {}
                    name = fn.get("name", "")
                    args = _coerce_arguments(fn.get("arguments"))
                    result = self.run_tool(name, args)
                    if name == "show_timetable" and result.get("text"):
                        extras["timetable"] = result
                    elif name == "generate_draft":
                        extras["generation"] = result
                    messages.append(
                        {
                            "role": "tool",
                            "tool_name": name,
                            "content": json.dumps(result),
                        }
                    )
            return {
                "reply": "I stopped after several tool calls. Please ask a more specific question.",
                "ollama": True,
                "pending_seed": self.pending_seed,
                **extras,
            }
        except Exception as exc:
            return {
                "reply": (
                    "The assistant could not reach Ollama. "
                    f"({exc}) The rest of the app still works."
                ),
                "ollama": False,
                "pending_seed": self.pending_seed,
            }

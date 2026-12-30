"""Simple login: hashed passwords, signed tokens and sample accounts."""
import base64
import hashlib
import hmac
import os

from app.models import User

SECRET = os.environ.get("APP_SECRET", "smart-timetable-dev-secret")

# username, password, role, teacher name, cohort name, repeater name
SAMPLE_USERS = [
    ("admin", "admin123", "admin", None, None, None),
    ("ahmed", "teacher123", "teacher", "Dr. Ahmed", None, None),
    ("basma", "teacher123", "teacher", "Dr. Basma", None, None),
    ("karim", "teacher123", "teacher", "Dr. Karim", None, None),
    ("lina", "teacher123", "teacher", "Dr. Lina", None, None),
    ("student1", "student123", "student", None, "CS-1", None),
    ("student2", "student123", "student", None, "CS-2", None),
    ("omar", "student123", "student", None, "CS-1", "Omar"),
    ("sara", "student123", "student", None, "CS-2", "Sara"),
]


def hash_password(username, password):
    return hashlib.sha256(f"{username}:{password}".encode("utf-8")).hexdigest()


def ensure_sample_users(session):
    """Create the sample accounts if they are not in the database yet."""
    existing = {u.username for u in session.query(User)}
    for username, password, role, teacher, cohort, repeater in SAMPLE_USERS:
        if username not in existing:
            session.add(
                User(
                    username=username,
                    password_hash=hash_password(username, password),
                    role=role,
                    teacher_name=teacher,
                    cohort_name=cohort,
                    repeater_name=repeater,
                )
            )
    session.commit()


def make_token(username):
    payload = base64.urlsafe_b64encode(username.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def read_token(token):
    """Return the username in a valid token, or None."""
    try:
        payload, sig = token.split(".", 1)
    except (ValueError, AttributeError):
        return None
    expected = hmac.new(SECRET.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        padded = payload + "=" * (-len(payload) % 4)
        return base64.urlsafe_b64decode(padded).decode("utf-8")
    except Exception:
        return None

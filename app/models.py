from datetime import datetime, timezone
from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    capacity: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))  # "class" or "lab"


class Teacher(Base):
    __tablename__ = "teachers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class Cohort(Base):
    __tablename__ = "cohorts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    size: Mapped[int] = mapped_column(Integer)
    working_days: Mapped[list] = mapped_column(JSON)  # e.g. ["Mon", "Tue"]


class Course(Base):
    __tablename__ = "courses"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    cohort_id: Mapped[int] = mapped_column(ForeignKey("cohorts.id"))
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"))
    theory_credits: Mapped[int] = mapped_column(Integer)
    lab_credits: Mapped[int] = mapped_column(Integer)
    cohort: Mapped["Cohort"] = relationship()
    teacher: Mapped["Teacher"] = relationship()


class Repeater(Base):
    __tablename__ = "repeaters"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    cohort_id: Mapped[int] = mapped_column(ForeignKey("cohorts.id"))
    extra_courses: Mapped[list] = mapped_column(JSON)  # list of course names
    cohort: Mapped["Cohort"] = relationship()


class TeacherUnavailability(Base):
    __tablename__ = "teacher_unavailability"
    id: Mapped[int] = mapped_column(primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"))
    day: Mapped[str] = mapped_column(String(3))
    start_slot: Mapped[int] = mapped_column(Integer)  # first blocked slot, 0 = 08:30
    end_slot: Mapped[int] = mapped_column(Integer)  # one past the last blocked slot
    teacher: Mapped["Teacher"] = relationship()


class TimetableRun(Base):
    __tablename__ = "timetable_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
    status: Mapped[str] = mapped_column(String(20))  # "feasible", "optimal", "infeasible"
    gaps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_limit_seconds: Mapped[int] = mapped_column(Integer, default=60)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    published: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(20))  # "admin", "teacher", "student"
    teacher_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cohort_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    repeater_name: Mapped[str | None] = mapped_column(String(100), nullable=True)


class ScheduledSession(Base):
    __tablename__ = "scheduled_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("timetable_runs.id"))
    course_id: Mapped[int] = mapped_column(ForeignKey("courses.id"))
    kind: Mapped[str] = mapped_column(String(10))  # "theory" or "lab"
    day: Mapped[str] = mapped_column(String(3))
    start_slot: Mapped[int] = mapped_column(Integer)
    end_slot: Mapped[int] = mapped_column(Integer)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id"))

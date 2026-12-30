import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from app.models import Base

DEFAULT_URL = "postgresql+psycopg2://postgres:postgres@localhost:5432/timetable"


def database_url(url=None):
    return url or os.environ.get("DATABASE_URL") or DEFAULT_URL


def make_engine(url=None):
    return create_engine(database_url(url))


def init_db(engine):
    Base.metadata.create_all(engine)
    # Add stage 2 columns to a timetable_runs table made by stage 1.
    columns = {c["name"] for c in inspect(engine).get_columns("timetable_runs")}
    with engine.begin() as conn:
        if "published" not in columns:
            conn.execute(
                text(
                    "ALTER TABLE timetable_runs "
                    "ADD COLUMN published BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
        if "published_at" not in columns:
            conn.execute(
                text("ALTER TABLE timetable_runs ADD COLUMN published_at TIMESTAMP NULL")
            )


def new_session(engine):
    return sessionmaker(bind=engine)()

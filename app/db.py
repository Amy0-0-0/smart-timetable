import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.models import Base

DEFAULT_URL = "postgresql+psycopg2://postgres:postgres@localhost:5432/timetable"


def database_url(url=None):
    return url or os.environ.get("DATABASE_URL") or DEFAULT_URL


def make_engine(url=None):
    return create_engine(database_url(url))


def init_db(engine):
    Base.metadata.create_all(engine)


def new_session(engine):
    return sessionmaker(bind=engine)()

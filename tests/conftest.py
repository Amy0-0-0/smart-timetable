import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from app.db import init_db, new_session
from app.models import Base
from app.seed import fetch_data, load_seed, store_seed

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def engine():
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        eng = create_engine(url)
    else:
        eng = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
    Base.metadata.drop_all(eng)
    init_db(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def seed_raw():
    return load_seed(ROOT / "seed.json")


@pytest.fixture
def data(engine, seed_raw):
    session = new_session(engine)
    store_seed(session, seed_raw)
    result = fetch_data(session)
    session.close()
    return result

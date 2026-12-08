"""Shared fixtures for tests that need Postgres (start it with:  docker compose up -d).
They use a separate database (grip_test) so your real data is never touched."""
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

TEST_URL = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://grip:grip@localhost:5432/grip_test")
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def _ensure_database(url: str) -> None:
    """Create the test database if it doesn't exist yet (connects to the main one to do it)."""
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            if not c.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": u.database}):
                c.execute(text(f'CREATE DATABASE "{u.database}"'))
    finally:
        admin.dispose()


def _alembic(url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["url"] = url
    return cfg


@pytest.fixture(scope="module")
def engine():
    try:
        _ensure_database(TEST_URL)
    except OperationalError:
        pytest.skip("Postgres isn't running. Start it with:  docker compose up -d")
    command.downgrade(_alembic(TEST_URL), "base")  # start from empty
    command.upgrade(_alembic(TEST_URL), "head")
    eng = create_engine(TEST_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine):
    """Each test runs inside a transaction that's rolled back afterwards."""
    with engine.connect() as conn:
        trans = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        trans.rollback()


@pytest.fixture
def alembic_cfg(engine) -> Config:
    """Alembic config pointed at the test database (for tests that run migrations)."""
    return _alembic(TEST_URL)

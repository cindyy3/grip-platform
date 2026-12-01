"""Database tests. They need Postgres running:  docker compose up -d
They use a separate database (grip_test) so your real data is never touched."""
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from backend.db import Approval, Grip, Scan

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


def test_migration_creates_the_tables(engine):
    assert {"scans", "grips", "approvals"} <= set(inspect(engine).get_table_names())


def test_migration_can_be_undone_and_redone(engine):
    command.downgrade(_alembic(TEST_URL), "base")
    assert "grips" not in inspect(engine).get_table_names()
    command.upgrade(_alembic(TEST_URL), "head")
    assert "grips" in inspect(engine).get_table_names()


def test_scan_grip_and_approvals_round_trip(session):
    scan = Scan(id="20261201-120000-abc123", kind="sweep", data={"frames": [1, 2, 3]})
    grip = Grip(id=scan.id, scan=scan, settings={"pen_diameter": 8, "grooves": []},
                summary={"problems": []}, stl_path="grips/20261201-120000-abc123.stl")
    session.add_all([scan, grip])
    session.flush()
    session.add_all([Approval(grip=grip, settings={"pen_diameter": 8}, stl_path="a1.stl"),
                     Approval(grip=grip, settings={"pen_diameter": 8.5}, stl_path="a2.stl")])
    session.flush()
    session.expire_all()

    got = session.get(Grip, scan.id)
    assert got.scan.data == {"frames": [1, 2, 3]}           # JSON comes back as it went in
    assert got.settings["pen_diameter"] == 8
    assert [a.stl_path for a in got.approvals] == ["a1.stl", "a2.stl"]   # history kept, in order
    assert got.created_at.tzinfo is not None                # timestamps carry a time zone


def test_json_columns_are_queryable(session):
    session.add(Scan(id="s1", kind="sweep", data={"pen": {"lengthMM": 138}}))
    session.add(Scan(id="s2", kind="capture", data={"object": {"lengthMM": 140}}))
    session.flush()
    sweeps = session.scalars(select(Scan.id).where(Scan.data["pen"]["lengthMM"].as_float() > 100)).all()
    assert sweeps == ["s1"]


def test_grip_needs_an_existing_scan(session):
    session.add(Grip(id="orphan", scan_id="does-not-exist", settings={}))
    with pytest.raises(IntegrityError):
        session.flush()


def test_scan_kind_is_checked(session):
    session.add(Scan(id="bad", kind="photo", data={}))
    with pytest.raises(IntegrityError):
        session.flush()

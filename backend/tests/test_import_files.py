"""Tests for copying backend/data files into Postgres. Need: docker compose up -d"""
import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

from backend.db import Approval, Grip, Scan
from backend.import_files import import_files, time_from_id

CAPTURE_ID = "20261120-160332-5ed30d"
SWEEP_ID = "20261124-004653-debc3d"


@pytest.fixture
def data_dir(tmp_path):
    """A small data folder laid out like the backend writes it."""
    for d in ("captures", "sweeps", "grips"):
        (tmp_path / d).mkdir()
    w = lambda p, obj: p.write_text(json.dumps(obj))
    w(tmp_path / "captures" / f"{CAPTURE_ID}.json", {"schema": "grip-capture/v1", "fingers": []})
    w(tmp_path / "sweeps" / f"{SWEEP_ID}.json", {"pen": {"lengthMM": 138}, "frames": []})
    g = tmp_path / "grips"
    # older grip: no summary file
    w(g / f"{CAPTURE_ID}.json", {"pen_diameter": 8, "grooves": []})
    (g / f"{CAPTURE_ID}.stl").write_text("solid")
    # newer grip: summary + an approval
    w(g / f"{SWEEP_ID}.json", {"pen_diameter": 8, "grooves": []})
    w(g / f"{SWEEP_ID}.summary.json", {"kind": "sweep", "problems": []})
    (g / f"{SWEEP_ID}.stl").write_text("solid")
    w(g / f"{SWEEP_ID}.approved.json", {"pen_diameter": 7.9, "grooves": [],
                                       "_approved_at": "2026-11-24T00:50:02.724337+00:00",
                                       "_based_on": SWEEP_ID})
    (g / f"{SWEEP_ID}.approved.stl").write_text("solid")
    return tmp_path


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_imports_everything(session, data_dir):
    report = import_files(session, data_dir)
    assert (report.scans, report.grips, report.approvals) == (2, 2, 1)
    assert report.warnings == []

    assert session.get(Scan, CAPTURE_ID).kind == "capture"
    sweep = session.get(Scan, SWEEP_ID)
    assert sweep.kind == "sweep" and sweep.data["pen"]["lengthMM"] == 138
    assert sweep.created_at == time_from_id(SWEEP_ID)

    old = session.get(Grip, CAPTURE_ID)
    assert old.summary is None and old.stl_path == f"grips/{CAPTURE_ID}.stl"
    # stored as real SQL NULL, so "grips without a summary" can be queried
    assert session.scalars(select(Grip.id).where(Grip.summary.is_(None))).all() == [CAPTURE_ID]
    new = session.get(Grip, SWEEP_ID)
    assert new.summary["kind"] == "sweep" and new.scan.id == SWEEP_ID

    (approval,) = new.approvals
    assert approval.settings == {"pen_diameter": 7.9, "grooves": []}   # bookkeeping keys dropped
    assert approval.approved_at == datetime.fromisoformat("2026-11-24T00:50:02.724337+00:00")
    assert approval.stl_path == f"grips/{SWEEP_ID}.approved.stl"


def test_running_twice_adds_nothing(session, data_dir):
    import_files(session, data_dir)
    again = import_files(session, data_dir)
    assert (again.scans, again.grips, again.approvals) == (0, 0, 0)
    assert again.skipped == 5
    assert (count(session, Scan), count(session, Grip), count(session, Approval)) == (2, 2, 1)


def test_grip_without_scan_is_reported_not_imported(session, data_dir):
    (data_dir / "grips" / "20261201-000000-orphan.json").write_text("{}")
    report = import_files(session, data_dir)
    assert report.grips == 2
    assert any("orphan" in w and "no scan" in w for w in report.warnings)


def test_new_files_are_picked_up_on_a_later_run(session, data_dir):
    import_files(session, data_dir)
    new_id = "20261208-120000-abcdef"
    (data_dir / "sweeps" / f"{new_id}.json").write_text("{}")
    (data_dir / "grips" / f"{new_id}.json").write_text("{}")
    report = import_files(session, data_dir)
    assert (report.scans, report.grips) == (1, 1)
    assert session.get(Grip, new_id).stl_path is None          # no STL on disk

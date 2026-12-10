"""Tests for the backend API. Run from the repo root:  pytest"""
import copy
import json
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.db import Approval, Grip, Scan
from backend.main import app, get_session

SAMPLE = Path(__file__).resolve().parents[2] / "generator" / "examples" / "captures" / "sample_capture.json"


@pytest.fixture
def client(tmp_path, monkeypatch, session):
    """The API, with STLs in a temp folder and records in the test database
    (each test's rows are rolled back afterwards; see conftest.py)."""
    monkeypatch.setenv("GRIP_DATA_DIR", str(tmp_path))
    app.dependency_overrides[get_session] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def capture():
    return json.loads(SAMPLE.read_text())


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_upload_builds_grip(client, capture, tmp_path, session):
    r = client.post("/captures", json=capture)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["measured"] == ["Thumb", "Middle"]
    assert body["estimated"] == ["Index"]
    assert body["problems"] == []
    assert body["gripLengthMM"] > 0
    assert body["startFromTipMM"] >= 0

    # saved in the database: the scan as sent, and the grip made from it
    cid = body["id"]
    assert session.get(Scan, cid).data == capture
    grip = session.get(Grip, cid)
    assert grip.scan_id == cid and grip.summary["id"] == cid
    assert grip.stl_path == f"grips/{cid}.stl" and (tmp_path / grip.stl_path).exists()

    # STL downloadable and valid
    stl = client.get(body["stlURL"])
    assert stl.status_code == 200
    f = tmp_path / "dl.stl"
    f.write_bytes(stl.content)
    assert trimesh.load(f).is_watertight


def test_upload_lists_capture(client, capture):
    cid = client.post("/captures", json=capture).json()["id"]
    assert cid in client.get("/captures").json()["captures"]


def test_pen_diameter_param(client, capture, session):
    cid = client.post("/captures", params={"pen_diameter": 10.5}, json=capture).json()["id"]
    assert session.get(Grip, cid).settings["pen_diameter"] == 10.5


def test_rejects_non_capture(client):
    r = client.post("/captures", json={"pen_diameter": 8})
    assert r.status_code == 422
    assert "schema" in r.json()["detail"]


def test_off_pen_finger_reported_as_estimated(client, capture):
    cap = copy.deepcopy(capture)
    cap["fingers"][0]["source"] = "measured"   # thumb claims measured...
    cap["joints"] = [{"name": "thumbIP", "alongMM": 50, "acrossMM": -8.2},
                     {"name": "thumbTip", "alongMM": 48, "acrossMM": -27.3}]  # ...but pad is off the pen
    body = client.post("/captures", json=cap).json()
    assert "Thumb" in body["estimated"]


def test_stl_download_rejects_bad_ids(client):
    assert client.get("/grips/..%2Fsecret.stl").status_code in (400, 404)
    assert client.get("/grips/nope.stl").status_code in (400, 404)
    assert client.get("/grips/20261120-000000-abcdef.stl").status_code == 404


# ---------- 3D sweeps ----------

def _sim_sweep():
    # reuse the simulated hand from the sweep measurement tests
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "generator" / "tests"))
    from test_sweep_measure import make_sweep
    return make_sweep()


def test_sweep_upload_builds_grip_with_3d_fingers(client, session):
    r = client.post("/sweeps", json=_sim_sweep())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["methods"] == {"Thumb": "3d", "Index": "3d", "Middle": "3d"}
    assert any("Pen measured" in n for n in body["notes"])
    assert body["problems"] == []
    assert session.get(Scan, body["id"]).kind == "sweep"
    assert client.get(body["stlURL"]).status_code == 200


def test_sweep_without_pen_taps_is_rejected_but_saved(client, session):
    sweep = _sim_sweep()
    del sweep["pen"]
    r = client.post("/sweeps", json=sweep)
    assert r.status_code == 422
    assert "pen taps" in r.json()["detail"]
    # the scan is kept for inspection, but no grip was made from it
    scan_id = r.json()["detail"].split("saved as sweep ")[1].rstrip(")")
    assert session.get(Scan, scan_id) is not None
    assert session.get(Grip, scan_id) is None


def test_quick_capture_reports_2d_methods(client, capture):
    body = client.post("/captures", json=capture).json()
    assert body["methods"] == {"Thumb": "2d", "Index": "estimated", "Middle": "2d"}


# ---------- Dashboard ----------

def test_grips_list_shows_uploads_newest_first(client, capture):
    first = client.post("/captures", json=capture).json()["id"]
    second = client.post("/sweeps", json=_sim_sweep()).json()["id"]
    grips = client.get("/grips").json()["grips"]
    assert [g["id"] for g in grips[:2]] == sorted([first, second], reverse=True)
    by_id = {g["id"]: g for g in grips}
    assert by_id[second]["kind"] == "sweep"
    assert by_id[second]["methods"] == {"Thumb": "3d", "Index": "3d", "Middle": "3d"}
    assert by_id[first]["kind"] == "capture"
    assert not by_id[first]["approved"]
    assert by_id[first]["createdAt"].startswith("20")


def test_grip_detail_has_settings_for_the_sliders(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    body = client.get(f"/grips/{gid}").json()
    assert len(body["settings"]["grooves"]) == 3
    assert body["summary"]["methods"]["Index"] == "estimated"
    assert body["approvedSettings"] is None
    assert body["stlURL"] == f"/grips/{gid}.stl"
    # fitted shape: grooves in the STL's coordinates, all within the grip
    fitted = body["fitted"]
    assert fitted["lengthMM"] == pytest.approx(body["summary"]["gripLengthMM"], abs=0.1)
    assert all(0 <= g["height"] <= fitted["lengthMM"] for g in fitted["grooves"])
    assert body["approvedFitted"] is None


def test_unknown_or_bad_grip_ids(client):
    assert client.get("/grips/20261120-000000-abcdef").status_code == 404
    assert client.get("/grips/not-an-id").status_code == 400


def test_preview_builds_and_caches(client, capture, tmp_path):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["outer_diameter"] = 22
    first = client.post(f"/grips/{gid}/preview", json=settings).json()
    assert first["problems"] == [] and first["stlURL"] and not first["cached"]
    stl = client.get(first["stlURL"])
    assert stl.status_code == 200
    f = tmp_path / "p.stl"
    f.write_bytes(stl.content)
    assert trimesh.load(f).extents[0] == pytest.approx(22, abs=0.2)
    again = client.post(f"/grips/{gid}/preview", json=settings).json()
    assert again["cached"] and again["stlURL"] == first["stlURL"]
    assert first["fitted"]["outerDiameter"] == 22


def test_preview_reports_problems_without_building(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["outer_diameter"] = 12          # walls too thin
    body = client.post(f"/grips/{gid}/preview", json=settings).json()
    assert body["problems"] and body["stlURL"] is None


def test_preview_rejects_unknown_settings(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    r = client.post(f"/grips/{gid}/preview", json={"pen_diamter": 8})
    assert r.status_code == 422
    assert "pen_diamter" in r.json()["detail"]


def test_approve_saves_design_and_keeps_original(client, capture, tmp_path):
    gid = client.post("/captures", json=capture).json()["id"]
    original = client.get(f"/grips/{gid}").json()["settings"]
    settings = copy.deepcopy(original)
    settings["grooves"][0]["depth"] = 3.0
    r = client.post(f"/grips/{gid}/approve", json=settings)
    assert r.status_code == 200
    assert client.get(r.json()["stlURL"]).status_code == 200
    detail = client.get(f"/grips/{gid}").json()
    assert detail["approvedSettings"]["grooves"][0]["depth"] == 3.0
    assert detail["settings"]["grooves"][0]["depth"] == original["grooves"][0]["depth"]
    assert {g["id"]: g for g in client.get("/grips").json()["grips"]}[gid]["approved"]


def test_approve_refuses_bad_design(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["outer_diameter"] = 12
    r = client.post(f"/grips/{gid}/approve", json=settings)
    assert r.status_code == 422
    assert r.json()["detail"]["problems"]


def test_dashboard_origin_allowed(client):
    r = client.get("/grips", headers={"Origin": "http://localhost:3000"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_dashboard_can_post_previews(client):
    # browsers ask permission (a "preflight") before POSTing JSON to another port
    r = client.options("/grips/20261120-000000-abcdef/preview", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_approving_again_uses_the_newest_and_keeps_history(client, capture, session, tmp_path):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    for depth in (3.0, 3.5):
        settings["grooves"][0]["depth"] = depth
        assert client.post(f"/grips/{gid}/approve", json=settings).status_code == 200
    detail = client.get(f"/grips/{gid}").json()
    assert detail["approvedSettings"]["grooves"][0]["depth"] == 3.5
    assert detail["approvedFitted"]["grooves"][0]["depth"] == 3.5
    assert detail["approvalCount"] == 2
    # both versions kept, each with its own STL file
    rows = session.scalars(select(Approval).where(Approval.grip_id == gid).order_by(Approval.id)).all()
    assert [a.settings["grooves"][0]["depth"] for a in rows] == [3.0, 3.5]
    assert len({a.stl_path for a in rows}) == 2 and all((tmp_path / a.stl_path).exists() for a in rows)


def test_refused_approval_saves_nothing(client, capture, session):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["outer_diameter"] = 12
    assert client.post(f"/grips/{gid}/approve", json=settings).status_code == 422
    assert session.scalar(select(func.count()).select_from(Approval)) == 0
    assert client.get(f"/grips/{gid}.approved.stl").status_code == 404


def test_imported_grip_without_summary_still_lists(client, session, tmp_path):
    """Grips imported from old files may have no summary or STL."""
    session.add(Scan(id="20261120-160332-5ed30d", kind="capture", data={}))
    session.add(Grip(id="20261120-160332-5ed30d", scan_id="20261120-160332-5ed30d",
                     settings={"pen_diameter": 8, "grooves": []}))
    session.flush()
    (item,) = client.get("/grips").json()["grips"]
    assert item["kind"] == "capture" and item["problems"] == [] and item["stlURL"] is None
    assert client.get("/grips/20261120-160332-5ed30d").json()["summary"] is None


def test_preview_with_a_groove_turned_off(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["grooves"][0]["enabled"] = False
    body = client.post(f"/grips/{gid}/preview", json=settings).json()
    assert body["problems"] == []
    assert [g["enabled"] for g in body["fitted"]["grooves"]] == [False, True, True]


def test_nose_cone_moves_grip_up_in_preview(client, capture):
    gid = client.post("/captures", json=capture).json()["id"]
    settings = client.get(f"/grips/{gid}").json()["settings"]
    settings["pen_taper_length"] = 40
    fitted = client.post(f"/grips/{gid}/preview", json=settings).json()["fitted"]
    assert fitted["gripStartMM"] == pytest.approx(40)
    assert fitted["shiftedUpMM"] > 0

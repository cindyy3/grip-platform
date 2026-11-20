"""Tests for the backend API. Run from the repo root:  pytest"""
import copy
import json
from pathlib import Path

import pytest
import trimesh
from fastapi.testclient import TestClient

from backend.main import app

SAMPLE = Path(__file__).resolve().parents[2] / "generator" / "examples" / "captures" / "sample_capture.json"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("GRIP_DATA_DIR", str(tmp_path))
    return TestClient(app)


@pytest.fixture
def capture():
    return json.loads(SAMPLE.read_text())


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_upload_builds_grip(client, capture, tmp_path):
    r = client.post("/captures", json=capture)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["measured"] == ["Thumb", "Middle"]
    assert body["estimated"] == ["Index"]
    assert body["problems"] == []
    assert body["gripLengthMM"] > 0
    assert body["startFromTipMM"] >= 0

    # files saved
    cid = body["id"]
    assert (tmp_path / "captures" / f"{cid}.json").exists()
    assert (tmp_path / "grips" / f"{cid}.json").exists()

    # STL downloadable and valid
    stl = client.get(body["stlURL"])
    assert stl.status_code == 200
    f = tmp_path / "dl.stl"
    f.write_bytes(stl.content)
    assert trimesh.load(f).is_watertight


def test_upload_lists_capture(client, capture):
    cid = client.post("/captures", json=capture).json()["id"]
    assert cid in client.get("/captures").json()["captures"]


def test_pen_diameter_param(client, capture, tmp_path):
    cid = client.post("/captures", params={"pen_diameter": 10.5}, json=capture).json()["id"]
    settings = json.loads((tmp_path / "grips" / f"{cid}.json").read_text())
    assert settings["pen_diameter"] == 10.5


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
    assert client.get("/grips/nope.stl").status_code == 404


# ---------- 3D sweeps ----------

def _sim_sweep():
    # reuse the simulated hand from the sweep measurement tests
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "generator" / "tests"))
    from test_sweep_measure import make_sweep
    return make_sweep()


def test_sweep_upload_builds_grip_with_3d_fingers(client, tmp_path):
    r = client.post("/sweeps", json=_sim_sweep())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["methods"] == {"Thumb": "3d", "Index": "3d", "Middle": "3d"}
    assert any("Pen measured" in n for n in body["notes"])
    assert body["problems"] == []
    assert (tmp_path / "sweeps" / f"{body['id']}.json").exists()
    assert client.get(body["stlURL"]).status_code == 200


def test_sweep_without_pen_taps_is_rejected_but_saved(client, tmp_path):
    sweep = _sim_sweep()
    del sweep["pen"]
    r = client.post("/sweeps", json=sweep)
    assert r.status_code == 422
    assert "pen taps" in r.json()["detail"]
    assert len(list((tmp_path / "sweeps").glob("*.json"))) == 1


def test_quick_capture_reports_2d_methods(client, capture):
    body = client.post("/captures", json=capture).json()
    assert body["methods"] == {"Thumb": "2d", "Index": "estimated", "Middle": "2d"}

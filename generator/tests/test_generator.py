"""Tests for the grip generator. Run from the repo root:  pytest"""
import json
from pathlib import Path

import pytest
import trimesh

from grip_generator import (
    GripParams, Groove, check, ellipsoid, fit_length, generate,
    load_params, params_from_dict, params_to_dict,
)

EXAMPLES = sorted((Path(__file__).parent.parent / "examples").glob("*.json"))


def build_mesh(params, tmp_path, name="grip.stl"):
    out = tmp_path / name
    generate(params, str(out))
    return trimesh.load(out)


# ---------- Example files ----------

def test_examples_exist():
    assert EXAMPLES, "no example JSON files found"


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_passes_checks(path):
    assert check(fit_length(load_params(path))) == []


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_example_builds_clean_mesh(path, tmp_path):
    params = fit_length(load_params(path))
    mesh = build_mesh(params, tmp_path)
    assert mesh.is_watertight, "mesh has holes, slicers may fail"
    assert len(mesh.split(only_watertight=False)) == 1, "grip came out in pieces"
    assert mesh.extents[2] == pytest.approx(params.length, abs=0.1)


def test_pen_default_matches_builtin_defaults():
    path = next(p for p in EXAMPLES if p.stem == "pen_default")
    assert load_params(path) == GripParams()


def test_left_handed_is_mirror_of_default(tmp_path):
    right = build_mesh(load_params(next(p for p in EXAMPLES if p.stem == "pen_default")), tmp_path, "r.stl")
    left = build_mesh(load_params(next(p for p in EXAMPLES if p.stem == "left_handed")), tmp_path, "l.stl")
    assert left.volume == pytest.approx(right.volume, rel=1e-3)
    # mirrored across the XZ plane: y of the center of mass flips sign
    assert left.center_mass[1] == pytest.approx(-right.center_mass[1], abs=0.05)
    assert left.center_mass[0] == pytest.approx(right.center_mass[0], abs=0.05)


# ---------- Checks catch bad designs ----------

def test_rejects_thin_wall():
    p = fit_length(GripParams(pen_diameter=10.5, outer_diameter=20))
    assert any("wall only" in msg for msg in check(p))


def test_rejects_groove_off_the_end():
    p = GripParams(length=20, grooves=[Groove(height=3, angle=0)])
    assert any("runs off the bottom" in msg for msg in check(p))


def test_rejects_too_much_plain_grip_on_top():
    p = GripParams(length=90)
    assert any("plain grip above the fingers" in msg for msg in check(p))


def test_rejects_groove_wider_than_long():
    p = fit_length(GripParams(grooves=[Groove(height=15, angle=0, width=20, length=12)]))
    assert any("length should be >= width" in msg for msg in check(p))


def test_generate_refuses_bad_design(tmp_path):
    with pytest.raises(ValueError, match="failed checks"):
        generate(GripParams(pen_diameter=10.5, outer_diameter=20), str(tmp_path / "x.stl"))


# ---------- Auto length ----------

def test_fit_length_wraps_fingers_with_margins():
    p = fit_length(GripParams())
    lowest = min(g.height - g.half_len for g in p.grooves)
    highest = max(g.height + g.half_len for g in p.grooves)
    assert lowest == pytest.approx(p.margin_below)
    assert p.length - highest == pytest.approx(p.margin_above)


def test_fit_length_leaves_manual_length_alone():
    p = GripParams(length=45)
    assert fit_length(p) is p


# ---------- Groove geometry ----------

def test_ellipsoid_is_centered_at_origin():
    # regression test: an earlier version was off-center by length/2 (grooves 10 mm too high)
    bb = ellipsoid(14, 20).val().BoundingBox()
    assert (bb.center.x, bb.center.y, bb.center.z) == pytest.approx((0, 0, 0), abs=0.01)
    assert (bb.xlen, bb.ylen, bb.zlen) == pytest.approx((14, 14, 20), abs=0.01)


def test_tilt_90_turns_groove_sideways():
    bb = ellipsoid(14, 20).rotate((0, 0, 0), (1, 0, 0), 90).val().BoundingBox()
    assert (bb.ylen, bb.zlen) == pytest.approx((20, 14), abs=0.01)


def test_half_len_accounts_for_tilt():
    assert Groove(height=0, angle=0, tilt=0).half_len == pytest.approx(10)
    assert Groove(height=0, angle=0, tilt=90).half_len == pytest.approx(7)


# ---------- JSON loading ----------

def test_json_round_trip():
    p = GripParams()
    assert params_from_dict(json.loads(json.dumps(params_to_dict(p)))) == p


def test_notes_are_ignored():
    p = params_from_dict({"_note": "hi", "grooves": [{"_note": "thumb", "height": 15, "angle": 0}]})
    assert p.grooves == [Groove(height=15, angle=0)]


def test_unknown_setting_gives_clear_error():
    with pytest.raises(ValueError, match="unknown setting.*pen_diamter"):
        params_from_dict({"pen_diamter": 8})


def test_groove_missing_height_gives_clear_error():
    with pytest.raises(ValueError, match="missing required.*height"):
        params_from_dict({"grooves": [{"angle": 0}]})


def test_bad_json_gives_clear_error(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text("{bad json")
    with pytest.raises(ValueError, match="not valid JSON"):
        load_params(f)


# ---------- Grip floor (min_bottom) ----------

def test_min_bottom_stops_grip_below_floor():
    p = fit_length(GripParams(min_bottom=0.0, grooves=[Groove(height=6, angle=0)]))
    # groove reaches 6 - 10 = -4, plus margin 8 would put the bottom at -12; the floor holds it at 0
    assert p.grooves[0].height == pytest.approx(6)
    assert check(p) == []


def test_without_floor_groove_off_bottom_is_rejected():
    p = GripParams(length=40, grooves=[Groove(height=6, angle=0)])
    assert any("runs off the bottom" in msg for msg in check(p))


def test_open_bottom_groove_builds_clean_mesh(tmp_path):
    p = GripParams(min_bottom=0.0, grooves=[Groove(height=6, angle=0), Groove(height=8, angle=120)])
    mesh = build_mesh(p, tmp_path)
    assert mesh.is_watertight
    assert len(mesh.split(only_watertight=False)) == 1

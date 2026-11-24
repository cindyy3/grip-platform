"""Tests for converting app captures into grip settings. Run from the repo root:  pytest"""
import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest
import trimesh

from capture_to_grip import capture_to_params, grip_start_from_tip, load_capture, main
from grip_generator import GripParams, check, fit_length, generate, load_params

SAMPLE = Path(__file__).parent.parent / "examples" / "captures" / "sample_capture.json"


@pytest.fixture
def capture():
    return load_capture(SAMPLE)


def test_measured_fingers_carry_over(capture):
    params, _ = capture_to_params(capture)
    thumb, _, middle = params.grooves
    assert (thumb.height, thumb.tilt) == (24.0, 38.0)
    assert (middle.height, middle.tilt) == (19.5, 64.0)


def test_angles_and_shapes_stay_default(capture):
    params, _ = capture_to_params(capture)
    for got, default in zip(params.grooves, GripParams().grooves):
        assert (got.angle, got.depth, got.width, got.length) == \
               (default.angle, default.depth, default.width, default.length)


def test_estimated_finger_follows_measured_ones(capture):
    # thumb is 9 mm above its default, middle 7.5 mm: average shift 8.25,
    # so the hidden index finger moves from its default 17 to ~25.2
    params, notes = capture_to_params(capture)
    assert params.grooves[1].height == pytest.approx(25.2, abs=0.1)
    assert any("Index: estimated" in n for n in notes)


def test_all_estimated_gives_default_grip(capture):
    cap = copy.deepcopy(capture)
    for f in cap["fingers"]:
        f["source"] = "estimated"
    params, notes = capture_to_params(cap)
    # Same as the defaults, except the floor that keeps the grip off the pen tip
    assert replace(params, min_bottom=None, pen_taper_length=None) == GripParams()
    assert any("No fingers were measured" in n for n in notes)


def test_tilt_direction_comes_from_defaults(capture):
    # The camera only gives tilt size; the sign (direction) comes from the default groove.
    params, _ = capture_to_params(capture)
    assert all(g.tilt >= 0 for g in params.grooves)


def test_pen_diameter_option(capture):
    params, _ = capture_to_params(capture, pen_diameter=10.5)
    assert params.pen_diameter == 10.5


def test_result_passes_checks_and_builds(capture, tmp_path):
    out = tmp_path / "grip.json"
    assert main([str(SAMPLE), "-o", str(out), "--stl"]) == 0
    params = load_params(out)
    assert check(fit_length(params)) == []
    mesh = trimesh.load(out.with_suffix(".stl"))
    assert mesh.is_watertight


def test_grip_position_on_pen(capture):
    params, _ = capture_to_params(capture, pen_taper=0)
    # lowest groove reach: middle at 19.5 minus its half-height, then margin_below
    lowest = min(g.height - g.half_len for g in params.grooves)
    assert grip_start_from_tip(params) == pytest.approx(lowest - params.margin_below)


def test_grip_starts_above_nose_cone(capture):
    params, notes = capture_to_params(capture, pen_taper=14)
    assert grip_start_from_tip(params) == pytest.approx(14)
    assert not any("guessed" in n for n in notes)


def test_nose_cone_guessed_when_not_entered(capture):
    params, notes = capture_to_params(capture)
    assert params.pen_taper_length == 15
    assert any("nose cone length not entered" in n for n in notes)


def test_rejects_non_capture_file(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"pen_diameter": 8}))
    with pytest.raises(ValueError, match="expected schema"):
        load_capture(f)


def test_rejects_missing_finger(tmp_path, capture):
    cap = copy.deepcopy(capture)
    cap["fingers"] = cap["fingers"][:2]
    f = tmp_path / "x.json"
    f.write_text(json.dumps(cap))
    with pytest.raises(ValueError, match="no entry for"):
        load_capture(f)


# ---------- Safety checks ----------

def _capture_with_joints(thumb_across=(-8.2, -27.3)):
    """A capture where all fingers are 'measured', with joints for the off-axis check.
    Default thumb numbers come from a real capture where the thumb wrapped in front of the pen."""
    return {
        "schema": "grip-capture/v1",
        "fingers": [
            {"finger": "Thumb", "heightMM": 50.0, "tiltDeg": 77.0, "source": "measured", "notes": []},
            {"finger": "Index", "heightMM": 19.7, "tiltDeg": 1.0, "source": "measured", "notes": []},
            {"finger": "Middle", "heightMM": 14.3, "tiltDeg": 11.0, "source": "measured", "notes": []},
        ],
        "joints": [
            {"name": "thumbIP", "alongMM": 52.7, "acrossMM": thumb_across[0]},
            {"name": "thumbTip", "alongMM": 48.5, "acrossMM": thumb_across[1]},
            {"name": "indexDIP", "alongMM": 30.6, "acrossMM": -6.6},
            {"name": "indexTip", "alongMM": 13.9, "acrossMM": -6.8},
            {"name": "middleDIP", "alongMM": 25.3, "acrossMM": 9.5},
            {"name": "middleTip", "alongMM": 8.3, "acrossMM": 12.7},
        ],
    }


def test_finger_off_the_pen_becomes_estimated():
    params, notes = capture_to_params(_capture_with_joints())
    assert any("Thumb: estimated" in n and "from the pen line" in n for n in notes)
    # placed by default spacing next to the measured index/middle, not at 50 mm
    assert params.grooves[0].height == pytest.approx(17.5, abs=0.1)


def test_finger_near_the_pen_stays_measured():
    params, notes = capture_to_params(_capture_with_joints(thumb_across=(-3.0, -6.0)))
    assert params.grooves[0].height == 50.0
    assert any("Thumb: measured" in n for n in notes)


def test_warns_when_measured_fingers_far_apart():
    # thumb near the pen line but 30+ mm above the others
    _, notes = capture_to_params(_capture_with_joints(thumb_across=(-3.0, -6.0)))
    assert any("WARNING" in n and "apart" in n for n in notes)


def test_thumb_held_high_does_not_warn():
    # a real grip: thumb about 25 mm above the middle finger
    cap = _capture_with_joints(thumb_across=(-3.0, -6.0))
    cap["fingers"][0]["heightMM"] = 39.0      # middle is at 14.3
    _, notes = capture_to_params(cap)
    assert not any("WARNING" in n and "apart" in n for n in notes)


def test_grip_never_covers_pen_tip():
    params, notes = capture_to_params(_capture_with_joints())
    assert grip_start_from_tip(params) >= -1e-9


def test_fingers_on_nose_cone_move_up_together(tmp_path):
    # Pads 8 mm from the tip, on a 14 mm nose cone: the grip starts at 14, and every
    # groove moves up the same amount so the lowest sits 3 mm onto the grip.
    cap = _capture_with_joints()
    for f in cap["fingers"]:
        f["heightMM"] = 8.0
    cap["fingers"][0]["heightMM"] = 12.0
    cap["joints"] = []   # skip the off-axis check
    params, notes = capture_to_params(cap, pen_taper=14)
    assert grip_start_from_tip(params) == pytest.approx(14)
    fitted = fit_length(params)
    heights = [g.height for g in fitted.grooves]
    assert min(heights) == pytest.approx(params.min_groove_on_grip)
    assert heights[0] - heights[1] == pytest.approx(4)            # spacing kept
    assert any("moved up 9 mm" in n for n in notes)
    assert any("open at the bottom edge" in n for n in notes)
    assert check(fit_length(params)) == []
    out = tmp_path / "g.stl"
    generate(params, str(out))
    assert trimesh.load(out).is_watertight


def test_finger_right_at_tip_moves_up_instead_of_failing():
    cap = _capture_with_joints()
    for f in cap["fingers"]:
        f["heightMM"] = 2.0
    cap["joints"] = []
    params, _ = capture_to_params(cap)
    assert check(fit_length(params)) == []


def test_estimated_finger_with_known_height_uses_it(capture):
    cap = copy.deepcopy(capture)
    index = next(f for f in cap["fingers"] if f["finger"] == "Index")
    index.update(source="estimated", heightMM=31.0, heightKnown=True, notes=["resting on another finger"])
    params, notes = capture_to_params(cap)
    assert params.grooves[1].height == 31.0          # not the default-spacing 25.2
    assert any("Index: estimated (default shape, placed at its measured height" in n for n in notes)

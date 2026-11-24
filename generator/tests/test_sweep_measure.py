"""Tests for 3D finger measurements from a sweep. Run from the repo root:  pytest

A simulated hand holds a tilted pen. Each finger is placed with a known height
up the pen, angle around it and tilt, using the same conventions as the grip
generator, then seen from a moving camera. The measurements must recover them.
"""
import copy

import numpy as np
import pytest
import trimesh

from capture_to_grip import capture_to_params
from grip_generator import GripParams, check, fit_length, generate
from sweep_measure import (
    finger_geometry_3d, measure_sweep, sweep_to_capture, triangulate_pen,
)
from sweep_sim import add_pen_taps, simulated_sweep

PEN_TIP = np.array([0.0, -0.03, 0.0])
PEN_AXIS = np.array([0.25, 0.95, 0.18]) / np.linalg.norm([0.25, 0.95, 0.18])   # tilted, like a real hold
PEN_LEN = 0.140
PAD_RADIUS = 0.009     # pad center ~9 mm from the pen's center line

# finger: (height mm, angle deg (thumb = 0), tilt deg, joint names, bone lengths mm (first, last))
TRUTH = {
    "Thumb":  (24.0, 0.0, 40.0, ("thumbMP", "thumbIP", "thumbTip"), (32, 25)),
    "Index":  (20.0, 115.0, 12.0, ("indexPIP", "indexDIP", "indexTip"), (24, 20)),
    "Middle": (15.0, 225.0, -25.0, ("middlePIP", "middleDIP", "middleTip"), (28, 21)),
}


def pen_basis():
    u = PEN_AXIS
    e1 = np.cross(u, [1.0, 0, 0])
    e1 /= np.linalg.norm(e1)
    return u, e1, np.cross(u, e1)


def build_hand(truth=TRUTH, pad_radius=PAD_RADIUS):
    """3D joint positions for fingers placed exactly per `truth`."""
    u, e1, e2 = pen_basis()
    points = {}
    for finger, (h, a, tilt, (base, mid, tip), (b1, b2)) in truth.items():
        a_r, t_r = np.radians(a), np.radians(tilt)
        r_hat = np.cos(a_r) * e1 + np.sin(a_r) * e2
        t_hat = np.cross(u, r_hat)
        pad = PEN_TIP + h / 1000 * u + pad_radius * r_hat
        groove_axis = np.cos(t_r) * u - np.sin(t_r) * t_hat   # generator convention
        d = -groove_axis                                       # finger points toward the pen tip
        mid_p = pad - 0.65 * b2 / 1000 * d
        points[mid] = mid_p
        points[tip] = mid_p + b2 / 1000 * d
        points[base] = mid_p - b1 / 1000 * d
    return points


def make_sweep(points=None, embed_camera=False, **kw):
    sweep = simulated_sweep(points or build_hand(), center=PEN_TIP + 0.02 * PEN_AXIS, **kw)
    return add_pen_taps(sweep, PEN_TIP, PEN_TIP + PEN_LEN * PEN_AXIS, length_mm=140,
                        embed_camera=embed_camera)


def angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def test_pen_is_located_in_3d():
    pen = triangulate_pen(make_sweep())
    assert pen.length_mm == pytest.approx(140, abs=1.5)
    assert np.linalg.norm(pen.tip - PEN_TIP) * 1000 < 1.5


def test_3d_measurements_recover_the_truth():
    m = measure_sweep(make_sweep())
    for finger, (h, a, tilt, *_ ) in TRUTH.items():
        f = m.fingers[finger]
        assert f.source == "3d", (finger, f.notes)
        assert f.height_mm == pytest.approx(h, abs=1.5), finger
        assert angle_diff(f.angle_deg, a) < 4, finger
        assert f.tilt_deg == pytest.approx(tilt, abs=4), finger
        assert f.tilt_signed


def test_tilt_and_angle_match_the_generator_convention():
    # Pen straight up the Z axis from the origin, like the generator's grip.
    # The generator makes a groove at `angle` with `tilt` by rotating the long
    # axis (0,0,1) about X by tilt, then about Z by angle.
    from sweep_measure import Pen3D
    pen = Pen3D(np.zeros(3), np.array([0, 0, 0.14]), 0.0)
    for angle in (0, 70, 200):
        for tilt in (-60, -20, 0, 35, 80):
            a, t = np.radians(angle), np.radians(tilt)
            axis = np.array([0, -np.sin(t), np.cos(t)])                    # Rx(tilt) @ z
            rz = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
            axis = rz @ axis
            center = rz @ np.array([0.009, 0, 0.02])
            base, tip = center + 0.013 * axis, center - 0.007 * axis        # pad at 65% from base
            h, raw_angle, got_tilt, r = finger_geometry_3d(base, tip, pen)
            assert got_tilt == pytest.approx(tilt, abs=1e-6), (angle, tilt)
            # raw angle has an arbitrary zero, but differences between grooves must match
            if angle == 0:
                zero = raw_angle
            assert angle_diff(raw_angle - zero, angle) < 1e-6
            assert h == pytest.approx(20, abs=1e-6)


def test_hidden_finger_falls_back_to_2d():
    sweep = make_sweep()
    for k, f in enumerate(sweep["frames"][:-1]):        # index tip jumps around except in the last frame
        if k % 3:
            for j in f["joints"]:
                if j["name"] == "indexTip":
                    j["x"] += 40 * (1 if k % 2 else -1)
    m = measure_sweep(sweep)
    assert m.fingers["Index"].source == "2d"
    assert m.fingers["Index"].angle_deg is None
    assert m.fingers["Thumb"].source == "3d"


def test_missing_finger_is_estimated():
    points = {k: v for k, v in build_hand().items() if not k.startswith("middle")}
    m = measure_sweep(make_sweep(points))
    assert m.fingers["Middle"].source == "estimated"


def test_angles_anchor_to_a_default_when_thumb_missing():
    points = {k: v for k, v in build_hand().items() if not k.startswith("thumb")}
    m = measure_sweep(make_sweep(points))
    assert m.fingers["Thumb"].source != "3d"
    # index lined up with its default 120 deg; middle keeps its true spacing (225 - 115 = 110)
    assert m.fingers["Index"].angle_deg == pytest.approx(120, abs=0.1)
    assert angle_diff(m.fingers["Middle"].angle_deg, 230) < 4


def test_pen_taps_from_one_viewpoint_are_rejected():
    sweep = make_sweep()
    sweep["pen"]["taps"] = [sweep["pen"]["taps"][0]] * 2
    with pytest.raises(ValueError, match="same viewpoint"):
        triangulate_pen(sweep)


def test_pen_length_reported():
    _, notes = sweep_to_capture(make_sweep())
    assert any("Pen measured 140 mm in 3D (entered 140 mm)" in n for n in notes)
    assert not any("WARNING" in n for n in notes)


def test_entered_pen_length_rescales_3d_distances():
    # the true pen is 140 mm; entering 147 (+5%) means "the world is 5% bigger than ARKit thinks"
    sweep = make_sweep()
    sweep["pen"]["lengthMM"] = 147
    m = measure_sweep(sweep)
    for finger, (h, *_ ) in TRUTH.items():
        assert m.fingers[finger].height_mm == pytest.approx(h * 1.05, abs=1.5), finger
    assert any("scaled by 1.05" in n for n in m.notes)
    assert not any("WARNING" in n for n in m.notes)


def test_big_pen_length_mismatch_warns():
    sweep = make_sweep()
    sweep["pen"]["lengthMM"] = 120
    m = measure_sweep(sweep)
    assert any("WARNING" in n and "off from what was entered" in n for n in m.notes)


def test_no_entered_length_uses_3d_length():
    sweep = make_sweep()
    del sweep["pen"]["lengthMM"]
    m = measure_sweep(sweep)
    assert any("no length entered" in n for n in m.notes)
    assert m.fingers["Index"].height_mm == pytest.approx(20, abs=1.5)


def test_pad_far_from_pen_is_not_trusted_in_3d():
    # pads 22 mm from the pen's center line: not really on the pen
    m = measure_sweep(make_sweep(build_hand(pad_radius=0.022)))
    assert all(f.source != "3d" for f in m.fingers.values())


def test_sweep_builds_a_grip_with_measured_angles(tmp_path):
    capture, _ = sweep_to_capture(make_sweep())
    params, notes = capture_to_params(capture)
    thumb, index, middle = params.grooves
    assert thumb.angle == pytest.approx(0, abs=4) or thumb.angle == pytest.approx(360, abs=4)
    assert angle_diff(index.angle, 115) < 4
    assert angle_diff(middle.angle, 225) < 4
    assert middle.tilt == pytest.approx(-25, abs=4)      # direction kept
    assert any("measured (3d)" in n for n in notes)
    assert check(fit_length(params)) == []
    out = tmp_path / "g.stl"
    generate(params, str(out))
    assert trimesh.load(out).is_watertight


def test_taps_with_their_own_camera_work_like_frame_taps():
    # the app sends taps with the snapshot's own camera instead of a frame index
    a = measure_sweep(make_sweep())
    b = measure_sweep(make_sweep(embed_camera=True))
    assert b.pen.length_mm == pytest.approx(a.pen.length_mm, abs=0.01)
    for finger in TRUTH:
        assert b.fingers[finger].source == a.fingers[finger].source
        assert b.fingers[finger].height_mm == pytest.approx(a.fingers[finger].height_mm, abs=0.01)


def _thumb_off_pen(radius=0.024):
    """Index and middle on the pen; thumb clearly seen but resting 24 mm out (on the index)."""
    points = build_hand()
    points.update({k: v for k, v in build_hand({"Thumb": TRUTH["Thumb"]}, pad_radius=radius).items()})
    return points


def test_finger_seen_off_the_pen_keeps_its_measured_height():
    m = measure_sweep(make_sweep(_thumb_off_pen()))
    thumb = m.fingers["Thumb"]
    assert thumb.source == "estimated" and thumb.height_known
    assert thumb.height_mm == pytest.approx(24, abs=1.5)        # truth: 24 mm from the tip
    assert thumb.angle_deg is None                               # angle/tilt not trusted
    assert any("24 mm from the pen's center line" in n and "resting on another finger" in n
               for n in thumb.notes)
    # the others are still measured on the pen, lined up to a default since the thumb isn't
    assert m.fingers["Index"].source == m.fingers["Middle"].source == "3d"


def test_off_pen_finger_lands_at_its_height_in_the_grip():
    capture, _ = sweep_to_capture(make_sweep(_thumb_off_pen()))
    thumb_entry = next(f for f in capture["fingers"] if f["finger"] == "Thumb")
    assert thumb_entry["source"] == "estimated" and thumb_entry["heightKnown"] is True
    params, notes = capture_to_params(capture)
    thumb = params.grooves[0]
    assert thumb.height == pytest.approx(24, abs=1.5)
    assert (thumb.angle, thumb.tilt) == (GripParams().grooves[0].angle, GripParams().grooves[0].tilt)
    assert any("placed at its measured height" in n for n in notes)

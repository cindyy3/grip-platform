"""Tests for 3D sweep triangulation. Run from the repo root:  pytest

Most tests use a simulated sweep: known 3D points, a camera moving in an arc
around them (using the same conventions as ARKit), and slightly noisy pixel
positions. Since we know the true answer, we can check accuracy exactly.
"""
from pathlib import Path

import numpy as np
import pytest

from sweep3d import (
    View, closest_point_to_rays, load_sweep, triangulate, triangulate_frames, triangulate_sweep,
    bone_report, finger_reliability, GRIP_FINGERS,
)

FX = FY = 1484.0
CX, CY = 961.0, 720.0
REAL_SWEEPS = sorted((Path(__file__).parent.parent / "examples" / "sweeps").glob("*.json"))


def look_at(position, target):
    """Camera-to-world rotation for a camera at `position` looking at `target` (ARKit style:
    camera looks down -Z, +Y roughly up)."""
    back = position - target
    back /= np.linalg.norm(back)                  # +Z points away from what we look at
    right = np.cross([0, 1, 0], back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    return np.column_stack([right, up, back])


def simulated_sweep(points, arc_deg=40, frames=40, radius=0.28, noise_px=1.0, drift_per_frame=None, seed=0):
    """Frames in the app's export format, for a camera arcing around the origin."""
    rng = np.random.default_rng(seed)
    out = []
    for k in range(frames):
        a = np.radians(-arc_deg / 2 + arc_deg * k / (frames - 1))
        pos = np.array([radius * np.sin(a), 0.05, radius * np.cos(a)])
        R = look_at(pos, np.zeros(3))
        T = np.eye(4)
        T[:3, :3], T[:3, 3] = R, pos
        view = View(pos, R, FX, FY, CX, CY)
        shift = drift_per_frame * k if drift_per_frame is not None else np.zeros(3)
        joints = []
        for name, X in points.items():
            u, v = view.project(np.asarray(X) + shift)
            joints.append({"name": name, "x": u + rng.normal(0, noise_px), "y": v + rng.normal(0, noise_px),
                           "confidence": 0.9})
        out.append({"t": k / 15, "cameraTransform": T.T.flatten().tolist(),
                    "intrinsics": [FX, 0, 0, 0, FY, 0, CX, CY, 1], "imageWidth": 1920, "imageHeight": 1440,
                    "joints": joints})
    return {"schema": "grip-sweep/v1", "coverageDeg": arc_deg, "frames": out}


HAND = {   # a few made-up points, meters, near the origin
    "indexDIP": [0.010, 0.020, 0.000],
    "indexTip": [0.012, 0.000, 0.004],
    "thumbTip": [-0.015, 0.008, 0.010],
}


def test_projection_and_ray_agree():
    pos = np.array([0.1, 0.05, 0.3])
    view = View(pos, look_at(pos, np.zeros(3)), FX, FY, CX, CY)
    X = np.array([0.01, 0.02, 0.0])
    u, v = view.project(X)
    d = view.ray(u, v)
    # the ray through X's pixel passes through X
    assert np.linalg.norm(np.cross(X - pos, d)) < 1e-9


def test_points_behind_camera_dont_project():
    pos = np.array([0, 0, 0.3])
    view = View(pos, look_at(pos, np.zeros(3)), FX, FY, CX, CY)
    assert view.project(np.array([0, 0, 0.6])) is None


def test_closest_point_to_exact_rays():
    X = np.array([0.1, -0.2, 0.3])
    origins = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)
    dirs = (X - origins) / np.linalg.norm(X - origins, axis=1, keepdims=True)
    assert np.allclose(closest_point_to_rays(origins, dirs), X)


def test_simulated_sweep_is_accurate_to_a_millimeter():
    result = triangulate_sweep(simulated_sweep(HAND, noise_px=1.0))
    for name, X in HAND.items():
        p = result.points[name]
        assert p.ok
        assert np.linalg.norm(p.position - X) * 1000 < 1.0, name


def test_outlier_views_are_dropped():
    sweep = simulated_sweep(HAND)
    for f in sweep["frames"][::7]:            # corrupt every 7th detection of indexTip
        for j in f["joints"]:
            if j["name"] == "indexTip":
                j["x"] += 60
    p = triangulate_sweep(sweep).points["indexTip"]
    assert p.views_used < p.views_total
    assert np.linalg.norm(p.position - HAND["indexTip"]) * 1000 < 1.0


def test_no_spread_means_not_ok():
    # camera barely moves: rays are almost parallel, so depth is unreliable
    result = triangulate_frames(simulated_sweep(HAND, arc_deg=2)["frames"])
    assert not result["indexTip"].ok


def test_moving_hand_uses_the_still_part():
    # hand still for the first 25 frames, then drifts 1.5 mm per frame
    still = simulated_sweep(HAND, frames=25, arc_deg=30)
    moving = simulated_sweep(HAND, frames=40, arc_deg=50, drift_per_frame=np.array([0.0015, 0, 0]), seed=1)
    sweep = {"schema": "grip-sweep/v1", "frames": still["frames"] + moving["frames"][25:]}
    result = triangulate_sweep(sweep)
    assert result.end_frame <= 30
    assert np.linalg.norm(result.points["indexTip"].position - HAND["indexTip"]) * 1000 < 2.0


# An index finger with realistic bones (PIP->DIP 24 mm, DIP->tip 20 mm), meters
INDEX = {
    "indexPIP": [0.0, 0.044, 0.0],
    "indexDIP": [0.0, 0.020, 0.0],
    "indexTip": [0.0, 0.000, 0.0],
}


def test_finger_with_plausible_bones_is_reliable():
    result = triangulate_sweep(simulated_sweep(INDEX))
    ok, reasons = result.fingers["Index"]
    assert ok, reasons


def test_finger_with_impossible_bone_is_not_reliable():
    # a consistently misplaced tip (e.g. Vision confusing it with another finger) makes a 45 mm bone
    bad = dict(INDEX, indexTip=[0.0, -0.025, 0.0])
    ok, reasons = triangulate_sweep(simulated_sweep(bad)).fingers["Index"]
    assert not ok
    assert any("indexDIP->indexTip" in r for r in reasons)


def test_missing_finger_is_not_reliable():
    ok, reasons = triangulate_sweep(simulated_sweep(INDEX)).fingers["Thumb"]
    assert not ok
    assert any("not triangulated" in r for r in reasons)


def test_views_that_mostly_disagree_are_not_trusted():
    sweep = simulated_sweep(INDEX)
    for k, f in enumerate(sweep["frames"]):   # tip jumps around in most frames
        if k % 3:
            for j in f["joints"]:
                if j["name"] == "indexTip":
                    j["x"] += 40 * (1 if k % 2 else -1)
    p = triangulate_frames(sweep["frames"])["indexTip"]
    assert not p.ok


@pytest.mark.skipif(not REAL_SWEEPS, reason="no real sweep files")
@pytest.mark.parametrize("path", REAL_SWEEPS, ids=lambda p: p.stem)
def test_real_sweep_finds_a_reliable_grip_finger(path):
    result = triangulate_sweep(load_sweep(path))
    reliable = [f for f, (ok, _) in result.fingers.items() if ok]
    assert reliable, result.fingers
    # every finger we call reliable has a realistic last bone
    for finger in reliable:
        _, mid, tip = GRIP_FINGERS[finger]["joints"]
        typical = GRIP_FINGERS[finger]["bones_mm"][1]
        mm = np.linalg.norm(result.points[mid].position - result.points[tip].position) * 1000
        assert 0.6 * typical <= mm <= 1.6 * typical, finger

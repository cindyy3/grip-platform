"""
Simulated sweeps for testing: known 3D points, a camera moving in an arc around
them (same conventions as ARKit and the app's export), slightly noisy pixels.
Because the true answer is known, tests can check accuracy exactly.
"""

import numpy as np

from sweep3d import View

FX = FY = 1484.0
CX, CY = 961.0, 720.0


def look_at(position, target):
    """Camera-to-world rotation for a camera at `position` looking at `target`
    (ARKit style: camera looks down -Z, +Y roughly up)."""
    back = np.asarray(position, float) - np.asarray(target, float)
    back /= np.linalg.norm(back)
    right = np.cross([0, 1, 0], back)
    right /= np.linalg.norm(right)
    up = np.cross(back, right)
    return np.column_stack([right, up, back])


def camera_path(frames=40, arc_deg=40, radius=0.28, center=(0, 0, 0)):
    center = np.asarray(center, float)
    for k in range(frames):
        a = np.radians(-arc_deg / 2 + arc_deg * k / (frames - 1))
        pos = center + np.array([radius * np.sin(a), 0.05, radius * np.cos(a)])
        yield View(pos, look_at(pos, center), FX, FY, CX, CY)


def simulated_sweep(points, arc_deg=40, frames=40, radius=0.28, noise_px=1.0,
                    drift_per_frame=None, seed=0, center=(0, 0, 0)):
    """A sweep dict in the app's export format."""
    rng = np.random.default_rng(seed)
    out = []
    for k, view in enumerate(camera_path(frames, arc_deg, radius, center)):
        T = np.eye(4)
        T[:3, :3], T[:3, 3] = view.rotation, view.position
        shift = drift_per_frame * k if drift_per_frame is not None else np.zeros(3)
        joints = []
        for name, X in points.items():
            u, v = view.project(np.asarray(X, float) + shift)
            joints.append({"name": name, "x": u + rng.normal(0, noise_px), "y": v + rng.normal(0, noise_px),
                           "confidence": 0.9})
        out.append({"t": k / 15, "cameraTransform": T.T.flatten().tolist(),
                    "intrinsics": [FX, 0, 0, 0, FY, 0, CX, CY, 1], "imageWidth": 1920, "imageHeight": 1440,
                    "joints": joints})
    return {"schema": "grip-sweep/v1", "coverageDeg": arc_deg, "frames": out}


def add_pen_taps(sweep, pen_tip, pen_end, tap_frames=(0, -1), noise_px=1.0, seed=1, length_mm=None,
                 embed_camera=False):
    """Simulate the therapist tapping the pen ends on some frames. With embed_camera,
    each tap carries its frame's camera and time, like the app's snapshots."""
    rng = np.random.default_rng(seed)
    from sweep3d import frame_view
    taps = []
    for i in tap_frames:
        idx = i % len(sweep["frames"])
        view = frame_view(sweep["frames"][idx])
        tip = np.array(view.project(np.asarray(pen_tip, float))) + rng.normal(0, noise_px, 2)
        end = np.array(view.project(np.asarray(pen_end, float))) + rng.normal(0, noise_px, 2)
        tap = {"tip": tip.tolist(), "end": end.tolist()}
        if embed_camera:
            f = sweep["frames"][idx]
            tap.update(t=f["t"], cameraTransform=f["cameraTransform"], intrinsics=f["intrinsics"])
        else:
            tap["frame"] = idx
        taps.append(tap)
    sweep["pen"] = {"taps": taps}
    if length_mm is not None:
        sweep["pen"]["lengthMM"] = length_mm
    return sweep

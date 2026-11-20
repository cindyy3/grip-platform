"""
3D sweep, step 2: triangulate hand points from a GripCapture sweep.

Each frame of a sweep has the camera's position/orientation (from ARKit) and
2D hand points (from Vision). For one hand point, every frame gives a ray from
the camera through that pixel. The 3D point is where those rays (nearly) meet:
the point closest to all of them, found by least squares. Rays that disagree a
lot (a bad detection in that frame) are dropped and the point is re-solved.

This only works if the hand holds still while the phone moves. If the hand
drifts during the sweep, rays from early and late frames point at different
places. So we look for the stretch of the sweep where the hand was stillest
(the time window whose rays agree best) and triangulate from that.

Run (from the generator folder):
    python sweep3d.py examples/sweeps/grip-sweep-....json

Conventions (from the app, see ios/.../Sweep.swift):
  cameraTransform: camera-to-world 4x4, column-major, meters; camera looks down -Z,
                   +X right and +Y up in the raw landscape image
  intrinsics:      3x3 column-major [fx,0,0, 0,fy,0, cx,cy,1], pixels
  joint x, y:      pixels in the raw landscape image, origin top-left (y down)
"""

from dataclasses import dataclass
from pathlib import Path
import argparse
import json
import sys

import numpy as np

SCHEMA = "grip-sweep/v1"
MIN_CONFIDENCE = 0.6        # ignore detections Vision isn't sure about
MAX_REPROJ_PX = 12.0        # a view whose ray misses the 3D point by more than this is an outlier
MIN_VIEWS = 6               # need at least this many agreeing views
MIN_SPREAD_DEG = 10.0       # the views must see the point from directions at least this far apart
MIN_AGREE_FRACTION = 0.6    # most views must agree; otherwise the detections are guesses that
                            # change with viewing angle (common for fingers hidden by the pen)


@dataclass
class View:
    """One camera view: where it is, how it's rotated, and its lens."""
    position: np.ndarray    # (3,) camera center in world, meters
    rotation: np.ndarray    # (3,3) camera-to-world rotation
    fx: float
    fy: float
    cx: float
    cy: float

    def ray(self, u: float, v: float) -> np.ndarray:
        """Unit direction (world) from the camera through pixel (u, v)."""
        d_cam = np.array([(u - self.cx) / self.fx, -(v - self.cy) / self.fy, -1.0])
        d = self.rotation @ d_cam
        return d / np.linalg.norm(d)

    def project(self, X: np.ndarray) -> tuple[float, float] | None:
        """Pixel where world point X appears, or None if it's behind the camera."""
        p = self.rotation.T @ (X - self.position)
        if p[2] >= 0:          # camera looks down -Z, so visible points have z < 0
            return None
        return self.fx * p[0] / -p[2] + self.cx, self.cy - self.fy * p[1] / -p[2]


@dataclass
class Point3D:
    name: str
    position: np.ndarray   # (3,) world, meters
    views_used: int
    views_total: int
    rms_px: float           # how well the rays agree (reprojection error)
    spread_deg: float       # how differently the views see it (more = better depth)

    @property
    def ok(self) -> bool:
        return (self.views_used >= MIN_VIEWS
                and self.spread_deg >= MIN_SPREAD_DEG
                and self.views_used >= MIN_AGREE_FRACTION * self.views_total)


def load_sweep(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text())
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{path}: expected schema '{SCHEMA}', got {data.get('schema')!r}")
    return data


def frame_view(frame: dict) -> View:
    T = np.array(frame["cameraTransform"], dtype=float).reshape(4, 4).T   # column-major -> matrix
    K = np.array(frame["intrinsics"], dtype=float).reshape(3, 3).T
    return View(position=T[:3, 3], rotation=T[:3, :3], fx=K[0, 0], fy=K[1, 1], cx=K[0, 2], cy=K[1, 2])


def closest_point_to_rays(origins: np.ndarray, dirs: np.ndarray) -> np.ndarray:
    """Least-squares point minimizing the summed squared distance to all rays."""
    A = np.zeros((3, 3))
    b = np.zeros(3)
    for o, d in zip(origins, dirs):
        P = np.eye(3) - np.outer(d, d)   # projects onto the plane perpendicular to the ray
        A += P
        b += P @ o
    return np.linalg.solve(A, b)


def spread_degrees(X: np.ndarray, origins: np.ndarray) -> float:
    """Largest angle between any two viewing directions toward X."""
    v = origins - X
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    cos = np.clip(v @ v.T, -1, 1)
    return float(np.degrees(np.arccos(cos.min())))


def triangulate(views: list[View], pixels: list[tuple[float, float]], name: str = "") -> Point3D | None:
    """Triangulate one point seen in several views, dropping outlier views."""
    total = len(views)
    keep = list(range(total))
    for _ in range(5):   # solve, drop the worst outliers, repeat
        if len(keep) < 2:
            return None
        origins = np.array([views[i].position for i in keep])
        dirs = np.array([views[i].ray(*pixels[i]) for i in keep])
        try:
            X = closest_point_to_rays(origins, dirs)
        except np.linalg.LinAlgError:
            return None
        errors = []
        for i in keep:
            proj = views[i].project(X)
            errors.append(np.inf if proj is None else np.hypot(proj[0] - pixels[i][0], proj[1] - pixels[i][1]))
        errors = np.array(errors)
        bad = errors > MAX_REPROJ_PX
        if not bad.any():
            break
        keep = [i for i, e in zip(keep, bad) if not e]
    origins = np.array([views[i].position for i in keep])
    rms = float(np.sqrt(np.mean(errors[errors <= MAX_REPROJ_PX] ** 2))) if len(keep) else float("inf")
    return Point3D(name, X, len(keep), total, rms, spread_degrees(X, origins))


def triangulate_frames(frames: list[dict]) -> dict[str, Point3D]:
    """Triangulate every hand joint from the given frames."""
    observations: dict[str, tuple[list[View], list[tuple[float, float]]]] = {}
    for frame in frames:
        view = frame_view(frame)
        for j in frame["joints"]:
            if j["confidence"] < MIN_CONFIDENCE:
                continue
            vs, ps = observations.setdefault(j["name"], ([], []))
            vs.append(view)
            ps.append((j["x"], j["y"]))
    points = {}
    for name, (vs, ps) in observations.items():
        p = triangulate(vs, ps, name)
        if p is not None:
            points[name] = p
    return points


# The fingers that touch the pen, with the joints we measure from and their
# typical bone lengths (mm, rough adult values) for a sanity check.
GRIP_FINGERS = {
    "Thumb": {"joints": ("thumbMP", "thumbIP", "thumbTip"), "bones_mm": (32, 25)},
    "Index": {"joints": ("indexPIP", "indexDIP", "indexTip"), "bones_mm": (24, 20)},
    "Middle": {"joints": ("middlePIP", "middleDIP", "middleTip"), "bones_mm": (28, 21)},
}
BONE_RANGE = (0.6, 1.6)   # measured / typical must fall in this range


def finger_reliability(points: dict[str, Point3D]) -> dict[str, tuple[bool, list[str]]]:
    """For each gripping finger: can we trust its 3D position? Returns (reliable, reasons).

    Needs its last two points (knuckle nearest the tip + tip) triangulated well,
    and every bone we can measure must have a plausible length. A badly guessed
    joint usually shows up as a bone that's far too short or too long.
    """
    out = {}
    for finger, info in GRIP_FINGERS.items():
        base, mid, tip = info["joints"]
        reasons = []
        for j in (mid, tip):
            if j not in points or not points[j].ok:
                reasons.append(f"{j} not triangulated reliably")
        bones = [((base, mid), info["bones_mm"][0]), ((mid, tip), info["bones_mm"][1])]
        for (a, b), typical in bones:
            if a in points and b in points and points[a].ok and points[b].ok:
                mm = float(np.linalg.norm(points[a].position - points[b].position)) * 1000
                lo, hi = BONE_RANGE
                if not lo * typical <= mm <= hi * typical:
                    reasons.append(f"{a}->{b} is {mm:.0f} mm (typical ~{typical}), so a point is probably wrong")
        out[finger] = (not reasons, reasons)
    return out


@dataclass
class SweepResult:
    points: dict[str, Point3D]
    first_frame: int        # window used (indices into sweep["frames"], end exclusive)
    end_frame: int
    total_frames: int

    @property
    def ok_points(self) -> int:
        return sum(p.ok for p in self.points.values())

    @property
    def fingers(self) -> dict[str, tuple[bool, list[str]]]:
        return finger_reliability(self.points)

    def score(self) -> tuple:
        """How good this window is: reliable grip fingers first, then good grip-finger
        points, then good points overall, then length (more views)."""
        key_joints = {j for f in GRIP_FINGERS.values() for j in f["joints"]}
        reliable = sum(ok for ok, _ in self.fingers.values())
        key_ok = sum(1 for j in key_joints if j in self.points and self.points[j].ok)
        return (reliable, key_ok, self.ok_points, self.end_frame - self.first_frame)


def triangulate_sweep(sweep: dict, min_window: int = 15, step: int = 5) -> SweepResult:
    """Triangulate from the stretch of the sweep where the hand was stillest.

    Tries time windows of different lengths and positions, and keeps the one
    where the gripping fingers (thumb, index, middle) come out best. See
    SweepResult.score.
    """
    frames = sweep["frames"]
    n = len(frames)
    best: SweepResult | None = None
    lengths = sorted({n, *range(min_window, n + 1, step)})
    for length in lengths:
        for start in range(0, n - length + 1, step):
            pts = triangulate_frames(frames[start:start + length])
            cand = SweepResult(pts, start, start + length, n)
            if best is None or cand.score() > best.score():
                best = cand
    return best if best is not None else SweepResult({}, 0, 0, n)


# Typical adult bone lengths (mm), as a sanity check on scale. Rough values;
# people vary by +/- 20% or more.
TYPICAL_BONES_MM = {
    ("indexMCP", "indexPIP"): 40, ("indexPIP", "indexDIP"): 24, ("indexDIP", "indexTip"): 20,
    ("middleMCP", "middlePIP"): 45, ("middlePIP", "middleDIP"): 28, ("middleDIP", "middleTip"): 21,
    ("ringPIP", "ringDIP"): 27, ("ringDIP", "ringTip"): 21,
    ("littlePIP", "littleDIP"): 19, ("littleDIP", "littleTip"): 18,
    ("thumbMP", "thumbIP"): 32, ("thumbIP", "thumbTip"): 25,
}


def bone_report(points: dict[str, Point3D]) -> list[tuple[str, float, float]]:
    out = []
    for (a, b), typical in TYPICAL_BONES_MM.items():
        if a in points and b in points and points[a].ok and points[b].ok:
            length = float(np.linalg.norm(points[a].position - points[b].position)) * 1000
            out.append((f"{a} -> {b}", length, typical))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Triangulate hand points from a GripCapture sweep.")
    ap.add_argument("sweep")
    args = ap.parse_args(argv)
    try:
        sweep = load_sweep(args.sweep)
    except (ValueError, FileNotFoundError) as e:
        print(f"Error: {e}")
        return 1
    result = triangulate_sweep(sweep)
    points = result.points
    frames = sweep["frames"]
    first_cam = frame_view(frames[0]).position
    used = result.end_frame - result.first_frame
    t0 = frames[0]["t"]
    print(f"{len(frames)} frames, coverage {sweep.get('coverageDeg')} deg")
    print(f"Hand was stillest in frames {result.first_frame}-{result.end_frame - 1} "
          f"({frames[result.first_frame]['t'] - t0:.1f}-{frames[result.end_frame - 1]['t'] - t0:.1f} s, "
          f"{used} of {len(frames)} frames); using those.\n")
    print(f"{'joint':<11}{'views':>11}{'rms px':>8}{'spread':>8}{'dist cm':>9}  ok")
    for name, p in sorted(points.items(), key=lambda kv: kv[0]):
        dist = np.linalg.norm(p.position - first_cam) * 100
        print(f"{name:<11}{p.views_used:>5}/{p.views_total:<5}{p.rms_px:>8.1f}{p.spread_deg:>7.0f}°{dist:>9.1f}  "
              f"{'yes' if p.ok else 'NO'}")
    print("\nGrip fingers:")
    for finger, (ok, reasons) in result.fingers.items():
        print(f"  {finger:<7}{'reliable' if ok else 'NOT reliable'}")
        for r in reasons:
            print(f"           - {r}")
    bones = bone_report(points)
    if bones:
        print("\nBone lengths (scale check; typical adult values are rough):")
        for label, mm, typical in bones:
            print(f"  {label:<24}{mm:6.1f} mm   (typical ~{typical})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

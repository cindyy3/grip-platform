"""
3D sweep, step 3: from triangulated hand points + the pen, measure each finger
the way the grip generator needs it, and combine 3D with 2D.

The app adds the pen to the sweep file: the therapist taps the pen's tip and
end on (at least) two frames from different angles:
    "pen": {"lengthMM": 140,            # optional, what the therapist entered
            "taps": [{"t": 12.3, "cameraTransform": [...], "intrinsics": [...],
                      "tip": [u, v], "end": [u, v]}, ...]}
Each tap carries the camera of the frame it was made on (the app snapshots
its own frames for tapping). A tap may instead say {"frame": i} to reuse
frames[i]'s camera. u, v = raw image pixels, like the joints.

For each gripping finger (thumb, index, middle) we use, in order:
  3D        if the sweep triangulated it reliably (see sweep3d.finger_reliability)
  2D        measured on the last tapped frame, like the app's quick capture
  estimated the default, placed by default spacing (done by capture_to_grip)

What 3D adds over 2D:
  - angle around the pen (2D can't see it). 0 deg = the thumb, like the generator.
  - tilt with its direction (2D only knows the size)
  - heights that don't depend on the pen being flat to the camera

Conventions match grip_generator.py: heights are mm along the pen from the
writing tip; angles go counterclockwise looking down the pen from its top end
toward the tip; tilt 0 = finger along the pen, 90 = across it, and the sign is
the direction the ellipsoid groove rotates (see grip_generator.build).
"""

from dataclasses import dataclass, field

import numpy as np

from grip_generator import GripParams
from sweep3d import (
    GRIP_FINGERS, MIN_CONFIDENCE, SweepResult, closest_point_to_rays, frame_view,
    spread_degrees, triangulate_sweep,
)

PAD_FRACTION = 0.65              # pad is 65% of the way from the last knuckle to the tip (same as the app)
MAX_PEN_RAY_GAP_MM = 6.0         # pen-end rays from the two taps should meet within this
MIN_PEN_SPREAD_DEG = 5.0         # the pen taps must come from noticeably different viewpoints
PAD_RADIUS_RANGE_MM = (4.0, 18.0)  # a pad touching an ~8-11 mm pen sits about this far from its
                                   # center line (pen radius + some of the finger's thickness)
MAX_SCALE_CORRECTION = 0.10        # warn if the entered pen length differs from the 3D one by more
SEGMENT_RANGE_2D_MM = (8.0, 35.0)  # same as the app's 2D check
MAX_OFF_AXIS_2D_MM = 15.0          # same as the app's 2D check
DEFAULT_ANGLES = {name: g.angle for name, g in zip(GRIP_FINGERS, GripParams().grooves)}


@dataclass
class Pen3D:
    tip: np.ndarray
    end: np.ndarray
    gap_mm: float        # how far apart the tap rays pass (lower = more consistent taps)

    @property
    def length_mm(self) -> float:
        return float(np.linalg.norm(self.end - self.tip)) * 1000

    def frame(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Unit vector along the pen (tip -> end) and two perpendicular unit vectors."""
        u = (self.end - self.tip) / np.linalg.norm(self.end - self.tip)
        helper = np.array([1.0, 0, 0]) if abs(u[0]) < 0.9 else np.array([0, 1.0, 0])
        e1 = np.cross(u, helper)
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(u, e1)                     # e1 -> e2 is counterclockwise around u
        return u, e1, e2


@dataclass
class FingerResult:
    finger: str
    source: str                   # "3d", "2d" or "estimated"
    height_mm: float | None = None
    angle_deg: float | None = None   # only from 3D
    tilt_deg: float | None = None
    tilt_signed: bool = False        # True when the tilt's direction is known (3D)
    height_known: bool = False       # estimated, but its height along the pen was measured in 3D
    notes: list[str] = field(default_factory=list)


def triangulate_pen(sweep: dict) -> Pen3D:
    pen = sweep.get("pen") or {}
    taps = pen.get("taps", [])
    if len(taps) < 2:
        raise ValueError("the sweep needs pen taps on at least two frames")
    frames = sweep["frames"]
    views = [frame_view(t if "cameraTransform" in t else frames[t["frame"]]) for t in taps]
    origins = np.array([v.position for v in views])
    same_view = ValueError("the pen taps are from almost the same viewpoint; tap on frames from "
                           "the start and the end of the sweep")
    if len({t.get("frame", t.get("t")) for t in taps}) < 2:
        raise same_view
    ends, gaps = {}, []
    for key in ("tip", "end"):
        dirs = np.array([v.ray(*t[key]) for v, t in zip(views, taps)])
        try:
            X = closest_point_to_rays(origins, dirs)
        except np.linalg.LinAlgError:
            raise same_view from None
        ends[key] = X
        gaps += [float(np.linalg.norm(np.cross(X - o, d))) * 1000 for o, d in zip(origins, dirs)]
        if spread_degrees(X, origins) < MIN_PEN_SPREAD_DEG:
            raise same_view
    return Pen3D(ends["tip"], ends["end"], max(gaps) * 2)


def _pad(base: np.ndarray, tip: np.ndarray) -> np.ndarray:
    return base + PAD_FRACTION * (tip - base)


def finger_geometry_3d(base: np.ndarray, tip: np.ndarray, pen: Pen3D) -> tuple[float, float, float, float]:
    """(height mm, raw angle deg, signed tilt deg, distance from pen axis mm) for one finger."""
    u, e1, e2 = pen.frame()
    pad = _pad(base, tip)
    rel = pad - pen.tip
    height = float(rel @ u)
    radial = rel - height * u
    radius = float(np.linalg.norm(radial))
    angle = float(np.degrees(np.arctan2(radial @ e2, radial @ e1)))

    # Tilt: finger direction, flattened onto the pen surface at the pad.
    r_hat = radial / radius if radius > 1e-9 else e1
    t_hat = np.cross(u, r_hat)                    # counterclockwise tangent
    d = tip - base
    d_t = d - (d @ r_hat) * r_hat
    # The generator rotates the groove's long axis from +u toward -t_hat as tilt grows.
    tilt = float(np.degrees(np.arctan2(-(d_t @ t_hat), d_t @ u)))
    # A groove has no front/back, so fold into (-90, 90].
    if tilt > 90:
        tilt -= 180
    elif tilt <= -90:
        tilt += 180
    return height * 1000, angle, tilt, radius * 1000


def measure_3d(result: SweepResult, pen: Pen3D, scale: float = 1.0) -> dict[str, FingerResult]:
    """3D measurements for the fingers the sweep triangulated reliably.

    scale multiplies all distances (from the entered pen length; see measure_sweep).
    Angles and tilts don't depend on scale."""
    out: dict[str, FingerResult] = {}
    raw_angles: dict[str, float] = {}
    for finger, (reliable, reasons) in result.fingers.items():
        if not reliable:
            continue
        _, mid, tip = GRIP_FINGERS[finger]["joints"]
        h, a, t, r = finger_geometry_3d(result.points[mid].position, result.points[tip].position, pen)
        h, r = h * scale, r * scale
        lo, hi = PAD_RADIUS_RANGE_MM
        if not lo <= r <= hi:
            # Seen clearly, but the pad isn't on the pen (e.g. a thumb resting on the
            # index finger). Its height is still real; its angle and tilt aren't.
            where = "close to" if r < lo else "far from"
            out[finger] = FingerResult(
                finger, "estimated", height_mm=h, height_known=True,
                notes=[f"measured in 3D, but its pad is {r:.0f} mm from the pen's center line "
                       f"({where} the pen for a finger touching it, expected {lo:.0f}-{hi:.0f} mm), "
                       "so it's probably resting on another finger rather than the pen. "
                       "Using the default groove shape at its measured height; "
                       "consider turning this groove off."])
            continue
        raw_angles[finger] = a
        out[finger] = FingerResult(finger, "3d", height_mm=h, tilt_deg=t, tilt_signed=True,
                                   notes=[f"{r:.0f} mm from the pen's center line"])

    # Angles are relative: the generator puts the thumb at 0. If the thumb wasn't
    # measured on the pen in 3D, line up the first 3D finger with its default angle instead.
    if raw_angles:
        anchor = "Thumb" if "Thumb" in raw_angles else next(iter(raw_angles))
        offset = DEFAULT_ANGLES[anchor] - raw_angles[anchor]
        for finger, a in raw_angles.items():
            out[finger].angle_deg = (a + offset) % 360
        if anchor != "Thumb":
            out[anchor].notes.append(f"angles lined up so the {anchor.lower()} is at its default "
                                     f"{DEFAULT_ANGLES[anchor]:.0f} deg (thumb not measured on the pen in 3D)")
    return out


def measure_2d(sweep: dict, pen_length_mm: float) -> dict[str, FingerResult]:
    """2D measurements on the last tapped frame, using the 3D pen length as the ruler."""
    tap = sweep["pen"]["taps"][-1]
    frames = sweep["frames"]
    if "frame" in tap:
        frame = frames[tap["frame"]]
    else:
        # the tracked frame closest in time to the tapped snapshot
        frame = min(frames, key=lambda f: abs(f["t"] - tap.get("t", frames[-1]["t"])))
    joints = {j["name"]: j for j in frame["joints"] if j["confidence"] >= MIN_CONFIDENCE}
    tip_px, end_px = np.array(tap["tip"], float), np.array(tap["end"], float)
    axis = end_px - tip_px
    axis_len = float(np.linalg.norm(axis))
    if axis_len < 1:
        return {}
    u = axis / axis_len
    mm_per_px = pen_length_mm / axis_len
    out = {}
    for finger, info in GRIP_FINGERS.items():
        _, mid, tip = info["joints"]
        if mid not in joints or tip not in joints:
            continue
        b = np.array([joints[mid]["x"], joints[mid]["y"]])
        t = np.array([joints[tip]["x"], joints[tip]["y"]])
        seg = float(np.linalg.norm(t - b)) * mm_per_px
        if not SEGMENT_RANGE_2D_MM[0] <= seg <= SEGMENT_RANGE_2D_MM[1]:
            continue
        rel = _pad(b, t) - tip_px
        along = float(rel @ u) * mm_per_px
        across = abs(float(rel[0] * u[1] - rel[1] * u[0])) * mm_per_px
        if across > MAX_OFF_AXIS_2D_MM:
            continue
        d = t - b
        tilt = float(np.degrees(np.arccos(min(1.0, abs(float(d @ u)) / float(np.linalg.norm(d))))))
        out[finger] = FingerResult(finger, "2d", height_mm=along, tilt_deg=tilt, tilt_signed=False)
    return out


@dataclass
class SweepMeasurement:
    fingers: dict[str, FingerResult]
    pen: Pen3D
    sweep_result: SweepResult
    notes: list[str]


def measure_sweep(sweep: dict) -> SweepMeasurement:
    """Triangulate, locate the pen, and measure each gripping finger.

    Order of trust: 3D on the pen > 3D but off the pen (estimated at its measured
    height) > 2D > estimated from defaults. A reliable 3D view beats 2D even when it
    says the finger is off the pen, because one photo can't see depth and 2D would
    happily measure a finger that's floating in front of the pen."""
    result = triangulate_sweep(sweep)
    pen = triangulate_pen(sweep)

    # ARKit's sense of distance can be off by a few percent without LiDAR. If the
    # therapist entered the pen's real length, trust that and rescale everything.
    entered = sweep["pen"].get("lengthMM")
    scale = entered / pen.length_mm if entered else 1.0
    if entered:
        notes = [f"Pen measured {pen.length_mm:.0f} mm in 3D (entered {entered:.0f} mm), "
                 f"so 3D distances were scaled by {scale:.2f}"]
        if abs(scale - 1) > MAX_SCALE_CORRECTION:
            notes.append(f"WARNING: the 3D pen length is {abs(scale - 1) * 100:.0f}% off from what was "
                         "entered. Check the pen length, or re-tap the pen ends more carefully.")
    else:
        notes = [f"Pen measured {pen.length_mm:.0f} mm in 3D (no length entered, using that)"]
    if pen.gap_mm > MAX_PEN_RAY_GAP_MM:
        notes.append(f"WARNING: the pen taps don't quite agree ({pen.gap_mm:.0f} mm apart); "
                     "3D results may be off. Re-tap the pen carefully.")
    three_d = measure_3d(result, pen, scale)
    two_d = measure_2d(sweep, entered or pen.length_mm)
    fingers = {}
    for finger in GRIP_FINGERS:
        if finger in three_d:          # on the pen, or reliably seen off it
            fingers[finger] = three_d[finger]
        elif finger in two_d:
            fingers[finger] = two_d[finger]
        else:
            reasons = result.fingers[finger][1] or ["not measured"]
            fingers[finger] = FingerResult(finger, "estimated", notes=reasons)
    return SweepMeasurement(fingers, pen, result, notes)


def sweep_to_capture(sweep: dict) -> tuple[dict, list[str]]:
    """Turn a sweep into the capture format capture_to_grip understands
    (plus angleDeg / tiltSigned / method for 3D fingers)."""
    m = measure_sweep(sweep)
    fingers = []
    for name, f in m.fingers.items():
        entry = {"finger": name,
                 "source": "estimated" if f.source == "estimated" else "measured",
                 "method": f.source,
                 "heightMM": round(f.height_mm, 1) if f.height_mm is not None else 0.0,
                 "tiltDeg": round(f.tilt_deg, 1) if f.tilt_deg is not None else 0.0,
                 "notes": f.notes}
        if f.angle_deg is not None:
            entry["angleDeg"] = round(f.angle_deg, 1)
        if f.tilt_signed:
            entry["tiltSigned"] = True
        if f.height_known:
            entry["heightKnown"] = True
        fingers.append(entry)
    pen_length = sweep["pen"].get("lengthMM") or m.pen.length_mm
    capture = {"schema": "grip-capture/v1", "createdAt": sweep.get("createdAt"),
               "object": {"type": "pen", "lengthMM": round(pen_length, 1)},
               "fingers": fingers, "joints": [],
               "_from_sweep": {"frames": len(sweep["frames"]),
                               "window": [m.sweep_result.first_frame, m.sweep_result.end_frame]}}
    return capture, m.notes

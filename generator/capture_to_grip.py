"""
Turn a capture exported by the GripCapture iOS app into grip settings
(and optionally an STL).

Run from the generator folder (venv active):
    python capture_to_grip.py examples/captures/sample_capture.json
    python capture_to_grip.py capture.json -o my_grip.json --stl
    python capture_to_grip.py capture.json --pen-diameter 10.5

What carries over from the capture:
  - finger heights along the pen -> groove heights
  - finger tilts -> groove tilts (the camera can't tell left from right tilt,
    so the direction comes from the default right-handed grooves)
What doesn't (yet):
  - angles around the pen: a single camera view can't measure them, so the
    default angles are kept. The 3D sweep will fix this.
Estimated fingers (hidden in the capture) keep their default shape, placed
relative to the measured fingers using the default spacing.

Safety checks:
  - A "measured" finger whose pad is far from the pen line isn't really on the
    pen (common for a thumb wrapped in front of the pen), so it's treated as
    estimated. Same rule as the app, so older capture files get it too.
  - The grip never extends past the pen's writing tip. A finger close to the
    tip gets a groove that opens out at the grip's bottom edge.
  - Measured fingers spread far apart along the pen get a warning.
"""

from dataclasses import replace
from pathlib import Path
import argparse
import json
import sys

from grip_generator import GripParams, Groove, fit_length, check, generate, params_to_dict, placement

SCHEMA = "grip-capture/v1"

# Which default groove belongs to which finger (same order as GripParams defaults)
FINGER_ORDER = ["Thumb", "Index", "Middle"]

# Knuckle nearest the tip + tip for each finger (joint names from the app)
FINGER_JOINTS = {"Thumb": ("thumbIP", "thumbTip"),
                 "Index": ("indexDIP", "indexTip"),
                 "Middle": ("middleDIP", "middleTip")}
PAD_FRACTION = 0.65        # same as the app: pad is 65% of the way from knuckle to tip
MAX_OFF_AXIS_MM = 15.0     # same as the app: pad farther than this from the pen line isn't on the pen
MAX_FINGER_SPREAD_MM = 30.0  # measured fingers farther apart than this along the pen look suspicious
                             # (real grips vary: a thumb held ~25 mm above the other fingers is normal for some people)


def load_capture(path: str | Path) -> dict:
    with open(path) as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}: not valid JSON ({e})") from None
    return validate_capture(data, source=str(path))


def validate_capture(data: dict, source: str = "capture") -> dict:
    """Check that data looks like a GripCapture export. Used for files and for
    captures uploaded to the backend."""
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected a JSON object")
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{source}: expected schema '{SCHEMA}', got {data.get('schema')!r}. "
                         "Is this a GripCapture export?")
    names = [f.get("finger") for f in data.get("fingers", [])]
    missing = [n for n in FINGER_ORDER if n not in names]
    if missing:
        raise ValueError(f"{source}: capture has no entry for {missing}")
    return data


def pad_off_axis_mm(capture: dict, finger: str) -> float | None:
    """Sideways distance of the finger pad from the pen line, from the saved joints.
    None if the joints aren't in the file."""
    joints = {j["name"]: j for j in capture.get("joints", [])}
    base_name, tip_name = FINGER_JOINTS[finger]
    if base_name not in joints or tip_name not in joints:
        return None
    base, tip = joints[base_name]["acrossMM"], joints[tip_name]["acrossMM"]
    return abs(base + PAD_FRACTION * (tip - base))


DEFAULT_TAPER_MM = 15.0   # typical pen nose cone; a guess until the therapist measures the pen


def capture_to_params(capture: dict, pen_diameter: float | None = None,
                      pen_taper: float | None = None) -> tuple[GripParams, list[str]]:
    """Returns (grip settings, list of notes about what was measured vs estimated).

    pen_taper: mm from the pen's point to where the barrel goes straight. The grip
    starts above it; if not given, a typical value is guessed and noted."""
    defaults = GripParams()
    default_grooves = dict(zip(FINGER_ORDER, defaults.grooves))
    fingers = {f["finger"]: dict(f) for f in capture["fingers"]}
    notes: list[str] = []

    # A finger whose pad isn't near the pen line isn't really touching the pen.
    for name in FINGER_ORDER:
        f = fingers[name]
        off = pad_off_axis_mm(capture, name)
        if f["source"] == "measured" and off is not None and off > MAX_OFF_AXIS_MM:
            f["source"] = "estimated"
            f["notes"] = [f"pad is {off:.0f} mm from the pen line, so it's probably not touching the pen here"]

    measured = [n for n in FINGER_ORDER if fingers[n]["source"] == "measured"]

    # Where to put estimated fingers: keep the default spacing, but shift it so it
    # lines up with the measured fingers (average offset measured - default).
    if measured:
        offset = sum(fingers[n]["heightMM"] - default_grooves[n].height for n in measured) / len(measured)
    else:
        offset = 0.0
        notes.append("No fingers were measured: this is the default grip.")

    grooves = []
    for name in FINGER_ORDER:
        f, d = fingers[name], default_grooves[name]
        if f["source"] == "measured":
            # A 2D capture only gives the tilt's size, so keep the default's direction.
            # A 3D sweep knows the direction ("tiltSigned") and the angle around the pen.
            if f.get("tiltSigned"):
                tilt = f["tiltDeg"]
            else:
                tilt = (-1 if d.tilt < 0 else 1) * f["tiltDeg"]
            angle = f.get("angleDeg", d.angle)
            grooves.append(replace(d, height=round(f["heightMM"], 1), tilt=round(tilt, 1),
                                   angle=round(angle, 1)))
            method = f" ({f['method']})" if f.get("method") else ""
            extra = f", angle {angle:.0f} deg" if "angleDeg" in f else ""
            notes.append(f"{name}: measured{method}, {f['heightMM']:.0f} mm from pen tip, "
                         f"tilt {tilt:.0f} deg{extra}")
        elif f.get("heightKnown"):
            # Seen clearly in 3D but not touching the pen: its height is real, the rest isn't.
            grooves.append(replace(d, height=round(f["heightMM"], 1)))
            reason = "; ".join(f.get("notes", [])) or "not on the pen"
            notes.append(f"{name}: estimated (default shape, placed at its measured height, "
                         f"{f['heightMM']:.0f} mm from pen tip). Reason: {reason}")
        else:
            grooves.append(replace(d, height=round(d.height + offset, 1)))
            reason = "; ".join(f.get("notes", [])) or "not measured"
            notes.append(f"{name}: estimated (default shape, placed by default spacing). Reason: {reason}")

    params = replace(defaults, grooves=grooves)
    if pen_diameter is not None:
        params = replace(params, pen_diameter=pen_diameter)

    # Measured fingers spread far apart along the pen? Probably a bad capture.
    if len(measured) >= 2:
        heights = [fingers[n]["heightMM"] for n in measured]
        spread = max(heights) - min(heights)
        if spread > MAX_FINGER_SPREAD_MM:
            notes.append(f"WARNING: measured fingers are {spread:.0f} mm apart along the pen "
                         f"(usually under {MAX_FINGER_SPREAD_MM:.0f}). Check the capture.")

    # Heights are mm from the pen's writing tip. The grip starts above the pen's
    # nose cone (a straight hole is loose on the taper); fingers lower than that
    # move up together. A finger near the grip's bottom gets an open notch.
    if pen_taper is None:
        pen_taper = DEFAULT_TAPER_MM
        notes.append(f"Pen nose cone length not entered; guessed {pen_taper:.0f} mm. Measure from the "
                     "point to where the barrel goes straight and set it in the dashboard.")
    params = replace(params, min_bottom=0.0, pen_taper_length=pen_taper)
    bottom, shift = placement(params)
    if shift > 0.05:
        notes.append(f"All grooves moved up {shift:.0f} mm so the grip sits on the straight part of the "
                     f"pen, above its {pen_taper:.0f} mm nose cone (finger spacing kept).")
    fitted = fit_length(params)
    if abs(bottom - pen_taper) < 1e-9:
        for name, g in zip(FINGER_ORDER, fitted.grooves):
            if g.enabled and g.height < g.half_len:
                notes.append(f"{name}: finger is close to the bottom of the grip, so its groove is "
                             f"open at the bottom edge")
    return params, notes


def grip_start_from_tip(params: GripParams) -> float:
    """How far from the pen's writing tip the bottom of the grip sits, mm."""
    return placement(params)[0]


def to_settings_dict(params: GripParams, capture: dict, notes: list[str]) -> dict:
    d = params_to_dict(params)
    d["_note"] = f"Generated from GripCapture export ({capture.get('createdAt', 'unknown time')}). " \
                 "Groove heights are mm from the pen's writing tip."
    d["_capture_notes"] = notes
    for g, name in zip(d["grooves"], FINGER_ORDER):
        g["_note"] = name.lower()
    return d


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Convert a GripCapture export into grip settings.")
    ap.add_argument("capture", help="capture JSON exported from the app")
    ap.add_argument("-o", "--output", help="settings JSON to write (default: <capture>_grip.json)")
    ap.add_argument("--pen-diameter", type=float, help="pen diameter in mm (default: generator default)")
    ap.add_argument("--pen-taper", type=float,
                    help=f"mm from the pen's point to where the barrel goes straight (default: guess {DEFAULT_TAPER_MM:.0f})")
    ap.add_argument("--stl", action="store_true", help="also build the STL")
    args = ap.parse_args(argv)

    try:
        capture = load_capture(args.capture)
        params, notes = capture_to_params(capture, args.pen_diameter, args.pen_taper)
        out = Path(args.output) if args.output else Path(Path(args.capture).stem + "_grip.json")
        out.write_text(json.dumps(to_settings_dict(params, capture, notes), indent=2))

        for n in notes:
            print(" -", n)
        start = round(grip_start_from_tip(params), 1) + 0.0   # + 0.0 turns -0.0 into 0.0
        print(f"Saved {out}  |  grip starts {start:.0f} mm from the pen tip")
        problems = check(fit_length(params))
        if problems:
            print("Warning: this design fails the generator's checks:\n  " + "\n  ".join(problems))
        if args.stl:
            generate(params, str(out.with_suffix(".stl")))
    except (ValueError, FileNotFoundError) as e:
        print(f"Error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

from dataclasses import dataclass, field, fields, replace, asdict
from pathlib import Path
import json
import math
import sys
import cadquery as cq


@dataclass
class Groove:
    """One finger rest, carved by subtracting an egg-shaped cutter (ellipsoid).

    The cutter is stretched in the direction the finger points, because a
    fingertip pad's contact patch is longer than it is wide. `tilt` rotates it
    to match the finger: 0 = along the pen, 90 = straight across the pen.
    """
    height: float          # mm from tip end of the grip (along Z) to the groove center
    angle: float           # degrees around the pen
    depth: float = 2.5     # how deep the groove cuts into the surface, mm
    width: float = 14.0    # across the finger pad, mm
    length: float = 20.0   # along the finger pad (the way the finger points), mm
    tilt: float = 0.0      # degrees; 0 = finger along the pen, 90 = across it
    enabled: bool = True   # False = no groove for this finger (kept so finger order stays the same)

    @property
    def half_len(self) -> float:
        """How far the groove reaches up/down the pen from its center (accounts for tilt)."""
        t = math.radians(self.tilt)
        return math.hypot(self.length / 2 * math.cos(t), self.width / 2 * math.sin(t))


@dataclass
class GripParams:
    pen_diameter: float = 8    # measured by the therapist, mm
    interference: float = 0.6      # hole is this much smaller so soft TPU squeezes on
    outer_diameter: float = 20.0   # thicker = less grip force; ergonomic pens are ~13-17 mm,
                                   # go thicker (22-26) only for very weak hands
    top_diameter: float | None = None  # set to taper the grip; None = straight
    length: float | None = None    # None = auto-fit to the grooves (recommended)
    margin_below: float = 8.0      # plain grip below the lowest finger, mm
    margin_above: float = 20.0     # plain grip above the highest finger, mm
    max_plain_top: float = 30.0    # warn if a hand-set length leaves more than this above the fingers
    min_bottom: float | None = None  # lowest allowed grip bottom, in groove-height units (e.g. 0 = the
                                     # pen tip when heights are mm from the tip). If set, grooves near
                                     # it may run off the bottom edge as open notches instead of failing.
    min_groove_on_grip: float = 3.0  # with min_bottom: a groove's center must be at least this far up
    pen_taper_length: float | None = None  # mm from the pen's point to where its barrel goes straight
                                     # (the nose cone). The grip starts above it so the straight hole
                                     # fits snugly; if fingers sit lower, all grooves move up together.
                                     # Same units as groove heights (mm from the tip). None = ignore.
    end_fillet: float = 3.0        # rounds the ends so nothing digs into skin
    min_wall: float = 2.0          # thinnest allowed wall (printability)
    grooves: list[Groove] = field(default_factory=lambda: [
        # tilt values are placeholder guesses for a typical tripod grip
        Groove(height=15, angle=0, depth=4, tilt=45),   # thumb: crosses diagonally
        Groove(height=17, angle=120, tilt=20),          # index: mostly along the pen
        # middle: pen rests on the SIDE of the last segment, not the pad,
        # so this is a shallow, wide cradle rather than a fingertip pocket
        Groove(height=12, angle=230, depth=1.5, width=16, length=22, tilt=70),
    ])


DEFAULT_PLAIN_LENGTH = 45.0  # mm, used when every groove is turned off


def placement(p: GripParams) -> tuple[float, float]:
    """(bottom, shift) for an auto-fit grip, in groove-height units (mm from the pen tip).

    shift: how far every groove moves up so no finger sits below the floor
    (min_bottom / the pen's nose cone). bottom: where the grip starts.
    """
    active = [g for g in p.grooves if g.enabled]
    floors = [f for f in (p.min_bottom, p.pen_taper_length) if f is not None]
    floor = max(floors) if floors else None
    shift = 0.0
    if floor is not None and active:
        lowest_center = min(g.height for g in active)
        shift = max(0.0, floor + p.min_groove_on_grip - lowest_center)
    if not active:
        return (floor or 0.0), shift
    lowest = min(g.height + shift - g.half_len for g in active)
    bottom = lowest - p.margin_below
    if floor is not None:
        bottom = max(bottom, floor)
    return bottom, shift


def fit_length(p: GripParams) -> GripParams:
    """If length is None, size the grip to the fingers.

    Groove heights are where the fingers sit. The grip starts margin_below under
    the lowest finger and ends margin_above over the highest one. Grooves are
    shifted so the bottom of the grip is Z=0.

    If min_bottom or pen_taper_length is set, the grip never starts below it
    (past the pen's writing tip, or on the tapered nose cone where a straight
    hole would be loose). A groove near that floor may run off the bottom edge
    as an open notch; if a finger sits lower than that, all grooves move up
    together (spacing kept) so the grip sits on the straight barrel.
    """
    if p.length is not None:
        return p
    active = [g for g in p.grooves if g.enabled]
    if not active:
        return replace(p, length=DEFAULT_PLAIN_LENGTH)
    bottom, shift = placement(p)
    highest = max(g.height + shift + g.half_len for g in active)
    grooves = [replace(g, height=g.height + shift - bottom) for g in p.grooves]
    length = highest + p.margin_above - bottom
    return replace(p, length=length, grooves=grooves)


def check(p: GripParams) -> list[str]:
    """Catch designs that would print badly or fit wrong, before building."""
    problems = []
    hole_r = (p.pen_diameter - p.interference) / 2
    outer_r = min(p.outer_diameter, p.top_diameter or p.outer_diameter) / 2
    for i, g in enumerate(p.grooves):
        if not g.enabled:
            continue
        wall = outer_r - g.depth - hole_r
        if wall < p.min_wall:
            problems.append(f"groove {i}: wall only {wall:.1f} mm (min {p.min_wall})")
        if g.length < g.width:
            problems.append(f"groove {i}: length should be >= width (finger pads are longer than wide)")
        if g.height > p.length - g.half_len:
            problems.append(f"groove {i}: runs off the top of the grip")
        floored = p.min_bottom is not None or p.pen_taper_length is not None
        if not floored and g.height < g.half_len:
            problems.append(f"groove {i}: runs off the bottom of the grip")
        if floored and g.height < p.min_groove_on_grip:
            problems.append(f"groove {i}: finger sits too close to the bottom of the grip "
                            f"(center {g.height:.1f} mm up, needs {p.min_groove_on_grip:.0f})")
    active = [g for g in p.grooves if g.enabled]
    if active:
        plain_top = p.length - max(g.height + g.half_len for g in active)
        if plain_top > p.max_plain_top:
            problems.append(f"{plain_top:.0f} mm of plain grip above the fingers "
                            f"(max {p.max_plain_top:.0f}); shorten length or use length=None")
    if p.end_fillet * 2 >= outer_r - hole_r:
        problems.append("end_fillet too large for the wall thickness")
    return problems


def ellipsoid(width: float, length: float) -> cq.Workplane:
    """Egg shape centered at the origin: `width` across, `length` along Z.

    Made by drawing half an ellipse and spinning it around the Z axis.
    """
    return (
        cq.Workplane("XZ")
        .ellipseArc(width / 2, length / 2, angle1=-90, angle2=90, startAtCurrent=False)
        .close()
        .revolve(360, (0, 0, 0), (0, 1, 0))
    )


def build(p: GripParams) -> cq.Workplane:
    hole_d = p.pen_diameter - p.interference
    r_bottom = p.outer_diameter / 2
    r_top = (p.top_diameter or p.outer_diameter) / 2

    # 1. Outer body: cylinder, or a cone if tapered
    if math.isclose(r_bottom, r_top):
        solid = cq.Solid.makeCylinder(r_bottom, p.length)
    else:
        solid = cq.Solid.makeCone(r_bottom, r_top, p.length)
    body = cq.Workplane("XY").add(solid)
    # 2. Round both ends
    body = body.edges().fillet(p.end_fillet)

    # 3. Carve each finger groove by subtracting an ellipsoid
    for g in p.grooves:
        if not g.enabled:
            continue
        # outer radius at this height (handles taper)
        r_here = r_bottom + (r_top - r_bottom) * (g.height / p.length)
        dist = r_here + g.width / 2 - g.depth   # cutter center distance from axis
        cutter = (
            ellipsoid(g.width, g.length)
            .rotate((0, 0, 0), (1, 0, 0), g.tilt)        # tilt to match the finger direction
            .translate((dist, 0, g.height))              # push into the surface at this height
            .rotate((0, 0, 0), (0, 0, 1), g.angle)       # swing around the pen to this finger
        )
        body = body.cut(cutter)

    # 4. Pen hole straight through
    hole = cq.Workplane("XY").circle(hole_d / 2).extrude(p.length)
    body = body.cut(hole)
    return body


def generate(p: GripParams, out_path: str = "grip.stl") -> None:
    p = fit_length(p)
    problems = check(p)
    if problems:
        raise ValueError("Design failed checks:\n  " + "\n  ".join(problems))
    grip = build(p)
    cq.exporters.export(grip, out_path)
    vol = grip.val().Volume()
    print(f"Saved {out_path}  |  length {p.length:.0f} mm  |  volume {vol/1000:.1f} cm^3  |  "
          f"hole {p.pen_diameter - p.interference:.1f} mm")


def _clean(d: dict, cls, where: str) -> dict:
    """Drop "_note"-style keys and reject unknown setting names with a clear message."""
    if not isinstance(d, dict):
        raise ValueError(f"{where}: expected an object like {{...}}, got {type(d).__name__}")
    allowed = {f.name for f in fields(cls)}
    d = {k: v for k, v in d.items() if not k.startswith("_")}
    unknown = sorted(set(d) - allowed)
    if unknown:
        raise ValueError(f"{where}: unknown setting(s) {unknown}. "
                         f"Valid settings: {sorted(allowed)}")
    return d


def params_from_dict(d: dict) -> GripParams:
    """Turn JSON-style data into GripParams (what the iOS app / backend will send)."""
    d = _clean(d, GripParams, "grip settings")
    if "grooves" in d:
        grooves = []
        for i, g in enumerate(d["grooves"]):
            g = _clean(g, Groove, f"groove {i}")
            missing = [k for k in ("height", "angle") if k not in g]
            if missing:
                raise ValueError(f"groove {i}: missing required setting(s) {missing}")
            grooves.append(Groove(**g))
        d["grooves"] = grooves
    return GripParams(**d)


def params_to_dict(p: GripParams) -> dict:
    """GripParams -> plain dict, ready for json.dump."""
    return asdict(p)


def load_params(path: str | Path) -> GripParams:
    with open(path) as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}: not valid JSON ({e})") from None
    return params_from_dict(data)


if __name__ == "__main__":
    # Usage:
    #   python grip_generator.py               
    #   python grip_generator.py examples/foo.json
    #   python grip_generator.py examples/foo.json out.stl
    try:
        if len(sys.argv) > 1:
            settings = Path(sys.argv[1])
            params = load_params(settings)
            out = sys.argv[2] if len(sys.argv) > 2 else settings.stem + ".stl"
        else:
            params, out = GripParams(), "grip.stl"
        generate(params, out)
    except (ValueError, FileNotFoundError) as e:
        print(f"Error: {e}")
        sys.exit(1)

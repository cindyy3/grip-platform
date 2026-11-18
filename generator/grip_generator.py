from dataclasses import dataclass, field
import math
import cadquery as cq


@dataclass
class Groove:
    """One finger rest, carved by subtracting a sphere."""
    height: float          # mm from tip end of the grip (along Z)
    angle: float           # degrees around the pen
    depth: float = 2.5     # how deep the groove cuts into the surface, mm
    width: float = 14.0    # roughly finger-pad width, mm (sphere diameter)


@dataclass
class GripParams:
    pen_diameter: float = 10.5     # measured by the therapist, mm
    interference: float = 0.6      # hole is this much smaller so soft TPU squeezes on
    outer_diameter: float = 24.0   # thicker = less grip force needed
    top_diameter: float | None = None  # set to taper the grip; None = straight
    length: float = 45.0
    end_fillet: float = 3.0        # rounds the ends so nothing digs into skin
    min_wall: float = 2.0          # thinnest allowed wall (printability)
    grooves: list[Groove] = field(default_factory=lambda: [
        Groove(height=15, angle=0),      # thumb
        Groove(height=17, angle=120),    # index finger
        Groove(height=12, angle=230),    # middle finger (side support)
    ])


def check(p: GripParams) -> list[str]:
    """Catch designs that would print badly or fit wrong, before building."""
    problems = []
    hole_r = (p.pen_diameter - p.interference) / 2
    outer_r = min(p.outer_diameter, p.top_diameter or p.outer_diameter) / 2
    for i, g in enumerate(p.grooves):
        wall = outer_r - g.depth - hole_r
        if wall < p.min_wall:
            problems.append(f"groove {i}: wall only {wall:.1f} mm (min {p.min_wall})")
        if not (g.width / 2 <= g.height <= p.length - g.width / 2):
            problems.append(f"groove {i}: runs off the end of the grip")
    if p.end_fillet * 2 >= outer_r - hole_r:
        problems.append("end_fillet too large for the wall thickness")
    return problems


def build(p: GripParams) -> cq.Workplane:
    hole_d = p.pen_diameter - p.interference
    r_bottom = p.outer_diameter / 2
    r_top = (p.top_diameter or p.outer_diameter) / 2

    # 1. Outer body: cylinder, or a cone if tapered
    body = cq.Workplane("XY").add(
        cq.Solid.makeCone(r_bottom, r_top, p.length)
    )
    # 2. Round both ends
    body = body.edges().fillet(p.end_fillet)

    # 3. Carve each finger groove by subtracting a sphere
    for g in p.grooves:
        # outer radius at this height (handles taper)
        r_here = r_bottom + (r_top - r_bottom) * (g.height / p.length)
        sphere_r = g.width / 2
        dist = r_here + sphere_r - g.depth   # sphere center distance from axis
        a = math.radians(g.angle)
        cutter = cq.Workplane("XY").sphere(sphere_r).translate(
            (dist * math.cos(a), dist * math.sin(a), g.height)
        )
        body = body.cut(cutter)

    # 4. Pen hole straight through
    hole = cq.Workplane("XY").circle(hole_d / 2).extrude(p.length)
    body = body.cut(hole)
    return body


def generate(p: GripParams, out_path: str = "grip.stl") -> None:
    problems = check(p)
    if problems:
        raise ValueError("Design failed checks:\n  " + "\n  ".join(problems))
    grip = build(p)
    cq.exporters.export(grip, out_path)
    vol = grip.val().Volume()
    print(f"Saved {out_path}  |  volume {vol/1000:.1f} cm^3  |  "
          f"hole {p.pen_diameter - p.interference:.1f} mm")


if __name__ == "__main__":
    # Example: patient with weak grip, slightly tapered grip
    generate(GripParams(pen_diameter=10.5, outer_diameter=26, top_diameter=22))

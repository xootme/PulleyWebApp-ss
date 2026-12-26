"""print_comp.py — how much 3D Print Compensation a pulley's teeth can take.

The owner's rule for every tool with teeth (2026-10-31, Controller's campaign
2026-10-31-print-compensation): 0 to 1.00 mm (cct_common's COMPENSATION_MIN/MAX_MM), and
each tooth keeps at least half its width. On a pulley the tooth is measured half-way up its
height, between the OD and the groove floor (the owner's choice, 2026-11-02: the tips are
fully rounded, so their flat land is nearly nothing and a cap there would always be 0). The
compensation moves the outline comp mm in, so the tooth loses about 2 x comp there (GT2 20T:
0.851 mm -> 0.663 mm at 0.1): the cap is a quarter of that width, on the nominal outline at
the design's own tooth count, rounded down to 0.01 by clamp_compensation and never above 1.00.
GT2 10T 0.18, HTD 5M 12T 0.29; 14M and up 1.00.

Grooves drawn on the finished pulley (ADR-026) are wider, so the teeth are narrower and the cap is
less than designs were made and paid for with. A value up to the old cap (BEFORE) is still taken,
and the part is made at the cap: made_at(). The design keeps the value it says, so it is the same
purchase (the owner, 2026-12-25)."""
from __future__ import annotations

import math
from functools import lru_cache

from cct_common.printer_settings import COMPENSATION_MAX_MM, clamp_compensation


# The cap until ADR-026, worked out with version 2.0.53: from this many teeth on, this many mm.
BEFORE = {
    ('HTD', '3M'): ((10, 0.22), (11, 0.23), (15, 0.24), (21, 0.25), (26, 0.27), (31, 0.28), (62, 0.29),
        (81, 0.26), (105, 0.27)),
    ('HTD', '5M'): ((12, 0.4), (14, 0.41), (16, 0.42), (17, 0.41), (18, 0.42), (22, 0.43), (26, 0.48),
        (32, 0.49), (45, 0.5), (78, 0.51), (81, 0.49), (120, 0.5)),
    ('HTD', '8M'): ((15, 0.63), (16, 0.64), (18, 0.65), (20, 0.66), (22, 0.7), (23, 0.71), (27, 0.72),
        (28, 0.68), (30, 0.69), (38, 0.7), (52, 0.71), (84, 0.72), (90, 0.71), (149, 0.72)),
    ('HTD', '14M'): ((18, 1),),
    ('HTD', '20M'): ((24, 1),),
    ('GT', '5M'): ((12, 0.46), (13, 0.47), (15, 0.48), (17, 0.49), (20, 0.5), (25, 0.51), (32, 0.52),
        (47, 0.53), (85, 0.54)),
    ('STD', '2M'): ((10, 0.17), (13, 0.18), (23, 0.19), (87, 0.2)),
    ('STD', '3M'): ((10, 0.26), (12, 0.27), (16, 0.28), (23, 0.29), (42, 0.3), (352, 0.31)),
    ('STD', '5M'): ((12, 0.46), (14, 0.47), (17, 0.48), (20, 0.49), (26, 0.5), (38, 0.51), (67, 0.52),
        (319, 0.53)),
    ('STD', '8M'): ((22, 0.8), (25, 0.81), (31, 0.82), (39, 0.83), (53, 0.84), (83, 0.85), (195, 0.86)),
    ('STD', '14M'): ((28, 1),),
    ('Imperial', 'MXL'): ((10, 0.18), (11, 0.19), (14, 0.2), (19, 0.21), (31, 0.22), (91, 0.23)),
    ('Imperial', 'XL'): ((10, 0.63), (11, 0.64), (12, 0.65), (13, 0.66), (15, 0.67), (17, 0.68),
        (20, 0.69), (24, 0.7), (30, 0.71), (41, 0.72), (66, 0.73), (163, 0.74)),
    ('Imperial', 'L'): ((10, 1),),
    ('Imperial', 'H'): ((10, 1),),
    ('Imperial', 'XH'): ((10, 1),),
    ('Imperial', 'XXH'): ((10, 1),),
    ('RPP', '3M'): ((8, 0.19), (9, 0.21), (10, 0.23), (11, 0.24), (12, 0.25), (13, 0.26), (15, 0.27),
        (18, 0.28), (21, 0.29), (26, 0.3), (41, 0.31), (67, 0.32), (186, 0.33)),
    ('RPP', '5M'): ((10, 0.37), (11, 0.38), (12, 0.4), (13, 0.41), (14, 0.42), (15, 0.43), (16, 0.44),
        (17, 0.45), (19, 0.46), (21, 0.47), (22, 0.44), (24, 0.45), (27, 0.46), (32, 0.47), (39, 0.48),
        (49, 0.49), (69, 0.5), (114, 0.51), (339, 0.52)),
    ('RPP', '8M'): ((22, 0.7), (23, 0.71), (25, 0.72), (27, 0.73), (30, 0.74), (34, 0.75), (39, 0.76),
        (46, 0.77), (56, 0.78), (72, 0.79), (100, 0.8), (166, 0.81), (496, 0.82)),
    ('RPP', '14M'): ((28, 1),),
    ('RPP', '20M'): ((30, 1),),
}


@lru_cache(maxsize=1024)
def tooth_width_mid(family: str, pitch: str, teeth: int) -> float:
    """A typical tooth's width (mm, along the circle) half-way between the OD and the groove
    floor, on the app's own outline with no compensation."""
    from shapely.geometry import LineString, Point, Polygon
    from exporters.step_exporter import _build_outline_points, _profile_key
    from geometry.pulley_geometry import PULLEY_SPECS
    spec = PULLEY_SPECS[_profile_key(family, pitch)]
    pts = _build_outline_points(family, pitch, int(teeth))[0]
    r_od = max(math.hypot(x, y) for x, y in pts)
    r = r_od - 1e-4 - 0.5 * spec['tooth_ht']
    circle = LineString(Point(0, 0).buffer(r, resolution=4096).exterior.coords)
    inter = Polygon(pts).buffer(0).intersection(circle)
    arcs = sorted(s.length for s in getattr(inter, 'geoms', [inter]) if s.length > 1e-6)
    return arcs[len(arcs) // 2] if arcs else 0.0


def cap(family: str, pitch: str, teeth: int) -> float:
    """The most compensation these teeth can take (mm): a quarter of the tooth's width at
    half its height, on the 0.01 grid, at most COMPENSATION_MAX_MM."""
    return clamp_compensation(COMPENSATION_MAX_MM, cap=tooth_width_mid(family, pitch, int(teeth)) / 4.0)


def accepted(family: str, pitch: str, teeth: int) -> float:
    """The most a design may say: the cap, or the one before ADR-026 where that was more."""
    before = [mm for start, mm in BEFORE.get((family, pitch), ()) if int(teeth) >= start]
    return max(cap(family, pitch, int(teeth)), before[-1] if before else 0.0)


def made_at(args):
    """(args with each pulley's compensation as it is made, a line for each one made at less than it
    says). A value over what is accepted is left as it is: labels.compensation refuses it."""
    from geometry import labels
    made, lines = {}, []
    for key, mm, family, pitch, teeth in labels.compensations(args):
        try:
            most, taken = cap(family, pitch, teeth), accepted(family, pitch, teeth)
        except (KeyError, ValueError, TypeError, IndexError):
            continue
        if most + 1e-9 < mm <= taken + 1e-9:
            made[key] = f"{most:g}"
            lines.append(f"{labels.label(key)} is made at {most:.2f} mm, the most these teeth take now. "
                         f"Your design still says {mm:.2f} mm.")
    if not made:
        return args, lines
    if hasattr(args, "getlist"):
        from werkzeug.datastructures import ImmutableMultiDict
        return ImmutableMultiDict([(k, made.get(k, v)) for k, v in args.items(multi=True)]), lines
    return {**args, **made}, lines

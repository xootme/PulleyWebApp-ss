"""
splines.py — splined bores (the hub side, an internal spline), shared by the
CCT tools: Sprocket Designer's bores (its ADR-021, where this came from) and
Timing Pulleys'.

    from cct_common import splines

    sp = splines.straight(6, 23, 26, 6)          # ISO 14: N × d × D × B
    sp = splines.involute(1.5, 20, 30, "flat")   # ISO 4156: m, z, pressure angle, root
    sp = splines.hex_bar(12.7, series="inch")    # hex bar: across flats (+ rounded corners)
    sp = splines.square_bar(19.05, series="wood")  # square bar: across flats, metal or wood (0.93.0)
    segs = splines.path(sp)                      # the hole, at the default fit: lines and arcs
    shaft = splines.shaft_path(sp)               # the mating shaft, at the default fit
    pts = splines.sample_closed(segs, 0.05)      # or points, for a mesh or a polygon
    pts = splines.printed(pts, 0.2, hole=True)   # 3D printing: the bore grows, a shaft shrinks

Four kinds:

* **Straight-sided, ISO 14:1982** — N equal slots of width B from the minor
  diameter d (the hub centres on it) out to the major diameter D. Table 1's
  light and medium series are the presets; any N × d × D × B can be typed.
* **Involute, ISO 4156** — module m, z teeth, pressure angle 30°, 37.5° or
  45° (30° also flat root). Pitch diameter m·z, base diameter m·z·cos α,
  basic space width and tooth thickness πm/2 on the pitch circle. Internal
  major m(z + 1.5 / 1.8 / 1.4 / 1.2), external major m(z + 1 / 1 / 0.9 / 0.8),
  external minor m(z − 1.5 / 1.8 / 1.4 / 1.2); internal minor
  D_Fe max + 2c_F, the external form diameter plus twice the form clearance
  0.1m (ISO 4156-1:2005, as its design worksheet computes them).
* **Hex bar** — a hexagonal shaft, across flats AF (the Spline's minor),
  sharp corners (across corners AF / cos 30°) or rounded to a circle (the
  major: "rounded hex" stock, e.g. REV's 1/2" at 13.75 mm). A flat faces +x.
  `series` says which retaining rings go on it: "metric" (DIN 471) or "inch"
  (SH / 5100) — the ring for a shaft the across-flats size, whose groove then
  runs round inside the flats (retaining_rings.for_spline).
* **Square bar** (0.93.0, the owner's "square all rec, texts ok") — a square
  shaft, across flats AF, a flat facing +x. `series` is the stock: "metric"
  or "inch" metal (H11 on h11, as hex), or "wood" (the hole 0.4 mm over
  nominal across flats; the bar nominal). Sharp stock gets corner relief:
  an ear, a circle of radius max(0.5 mm, 4 % of AF) on each of the hole's
  corners, so a sharp bar seats in a printed hole; rounded stock (corner_r)
  gets a hole whose corners follow it. The Spline's major is the hole's
  farthest reach (corner and ear), so a wall or reach check reading it holds.
  No retaining rings (round grooves): set screws or a collar. Not in TYPES
  until each app adopts it (ALL_TYPES has it): an app that lists TYPES as
  its choices would otherwise offer it before it can make it.

**The default fit** (the only one offered): each part is drawn at the middle
of its tolerance zone, so the pair has the fit's mean clearance.
* ISO 14 **sliding**: hole B H9, D H10, d H7 (not treated after broaching);
  shaft B d10, D a11, d f7 (ISO 14:1982 Table 2; zones from ISO 286).
* Hex bar: **H11 hole on an h11 bar**, across flats and across corners —
  EN 10278 gives bright hexagon bar h11 up to 80 mm (h12 above); no standard
  covers the hole, so it takes the matching H11 (ISO 286-2). Metal square
  bar the same (EN 10278 square bar h11); wood: the hole 0.4 mm looser.
* ISO 4156 **H/h, tolerance class 6**: the space width and tooth thickness
  each vary by T + λ = 2.5 (10 i* + 40 i**) µm, i* = 0.45 ∛D + 0.001 D and
  i** = 0.45 ∛(πm/2) + 0.001 πm/2 (which reproduces the worksheet's 0.034 /
  0.054 / 0.084 / 0.134 mm for classes 4-7 exactly); diameters are drawn at
  their maximum material limit, since the form clearance keeps them apart.

Profiles are exact Line/Arc primitives, so a DXF or SVG carries true
geometry: the straight-sided hole is lines and arcs outright; each involute
flank is replaced by tangent circular arcs within FLANK_TOL of the true
involute. Paths are closed, counter-clockwise, the first slot/space on +x
(where a D-flat or key would sit). Only the geometry lives here; where the
hole goes and how a part's mesh or solid is cut stays in each app.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

FLANK_TOL = 0.001          # mm: the arcs' furthest from the true involute

TYPES = ("straight", "involute", "hex")
ALL_TYPES = TYPES + ("square",)     # 0.93.0: an app moves to this when it adopts the square bar

# How a figure is known: the standard's own, a secondary source, or an
# estimate (the looser published value) that an app marks approximate.
STD, SEC, EST = "STD", "SEC", "EST"

Point = tuple[float, float]


# ── Primitives ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Line:
    p0: Point
    p1: Point

    @property
    def start(self) -> Point:
        return self.p0

    @property
    def end(self) -> Point:
        return self.p1

    @property
    def length(self) -> float:
        return math.dist(self.p0, self.p1)

    def reversed(self) -> "Line":
        return Line(self.p1, self.p0)

    def sample(self, max_step: float) -> list[Point]:
        return [self.p0, self.p1]


@dataclass(frozen=True)
class Arc:
    center: Point
    radius: float
    start_angle: float       # radians, CCW from +x
    sweep: float             # signed: > 0 is counter-clockwise

    def point_at(self, ang: float) -> Point:
        return (self.center[0] + self.radius * math.cos(ang),
                self.center[1] + self.radius * math.sin(ang))

    @property
    def end_angle(self) -> float:
        return self.start_angle + self.sweep

    @property
    def start(self) -> Point:
        return self.point_at(self.start_angle)

    @property
    def end(self) -> Point:
        return self.point_at(self.end_angle)

    @property
    def length(self) -> float:
        return abs(self.sweep) * self.radius

    def reversed(self) -> "Arc":
        return Arc(self.center, self.radius, self.end_angle, -self.sweep)

    def sample(self, max_step: float) -> list[Point]:
        n = max(1, math.ceil(self.length / max_step))
        return [self.point_at(self.start_angle + self.sweep * i / n) for i in range(n + 1)]


Segment = Line | Arc


def sample_closed(segments: list[Segment], max_step: float, eps: float = 1e-7) -> list[Point]:
    """Ring points for a closed path (chords no longer than max_step), without
    repeating the start point — a ~1e-14 mm closing edge reads as a
    self-intersection to shapely."""
    pts: list[Point] = []
    for seg in segments:
        s = seg.sample(max_step)
        pts.extend(s if not pts else s[1:])
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < eps:
        pts.pop()
    return pts


# ── Standards ─────────────────────────────────────────────────────────────────

# ISO 14:1982 Table 1, nominal dimensions (N, d, D, B), light and medium series.
ISO14_LIGHT = [
    (6, 23, 26, 6), (6, 26, 30, 6), (6, 28, 32, 7), (8, 32, 36, 6), (8, 36, 40, 7),
    (8, 42, 46, 8), (8, 46, 50, 9), (8, 52, 58, 10), (8, 56, 62, 10), (8, 62, 68, 12),
    (10, 72, 78, 12), (10, 82, 88, 12), (10, 92, 98, 14), (10, 102, 108, 16),
    (10, 112, 120, 18),
]
ISO14_MEDIUM = [
    (6, 11, 14, 3), (6, 13, 16, 3.5), (6, 16, 20, 4), (6, 18, 22, 5), (6, 21, 25, 5),
    (6, 23, 28, 6), (6, 26, 32, 6), (6, 28, 34, 7), (8, 32, 38, 6), (8, 36, 42, 7),
    (8, 42, 48, 8), (8, 46, 54, 9), (8, 52, 60, 10), (8, 56, 65, 10), (8, 62, 72, 12),
    (10, 72, 82, 12), (10, 82, 92, 12), (10, 92, 102, 14), (10, 102, 112, 16),
    (10, 112, 125, 18),
]
ISO14_SOURCE = "ISO 14:1982 Table 1"

# ISO 4156 modules (Introduction): 30° and 37.5°, and 45°.
MODULES = {30: (0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5, 6, 8, 10),
           37.5: (0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 5, 6, 8, 10),
           45: (0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5)}
# (pressure angle, root) -> (internal major k, form tooth height / m, minimum root
# radius / m, external major k, external minor k), all times the module:
# internal major = m(z + k), external major = m(z + k), external minor = m(z − k).
# ISO 4156-1:2005 Table 1, as the project's design worksheet (iso4156-spline-
# design-calcs.pdf) applies it.
INVOLUTE = {
    (30, "flat"): (1.5, 0.6, 0.2, 1.0, 1.5),
    (30, "fillet"): (1.8, 0.6, 0.4, 1.0, 1.8),
    (37.5, "fillet"): (1.4, 0.55, 0.3, 0.9, 1.4),
    (45, "fillet"): (1.2, 0.5, 0.25, 0.8, 1.2),
}
FORM_CLEARANCE = 0.1        # c_F / m
INVOLUTE_SOURCES = {
    STD: "ISO 4156-1:2005 (the project's design worksheet, iso4156-spline-design-calcs.pdf)",
    SEC: "ANSI B92.1 internal minor diameter (N − 1)/P, via Engineers Edge",
    EST: "The looser published figure; ISO 4156's table isn't in the public preview",
}
ISO14_FIT = {"hole": {"B": "H9", "D": "H10", "d": "H7"},
             "shaft": {"B": "d10", "D": "a11", "d": "f7"}}     # sliding, ISO 14:1982 Table 2
ISO14_FIT_SOURCE = "ISO 14:1982 Table 2, sliding (zones: ISO 286-2)"
INVOLUTE_CLASS = 6          # tolerance class of the default H/h fit

# Hex bar: EN 10278 bright hexagon bar h11 to 80 mm; the hole the matching H11.
HEX_FIT = {"hole": "H11", "shaft": "h11"}
HEX_FIT_SOURCE = "EN 10278 hexagon bar h11, H11 hole (zones: ISO 286-2)"
HEX_MAX_AF = 80.0
HEX_SERIES = ("metric", "inch")
# Common stock, across flats. Metric (mm): bright hex bar sizes; inch: the
# fractional sizes (FRC robots: 3/8" and 1/2"). Presets only — any AF can be typed.
HEX_METRIC = [5, 6, 8, 10, 12, 13, 14, 17, 19, 22, 24, 27, 30, 32]
HEX_INCH = [("1/4", 0.25), ("5/16", 0.3125), ("3/8", 0.375), ("7/16", 0.4375), ("1/2", 0.5),
            ("9/16", 0.5625), ("5/8", 0.625), ("3/4", 0.75), ("7/8", 0.875), ("1", 1.0)]
# Rounded hex stock with a published across-corners figure: (name, AF mm, AC mm, series).
HEX_ROUNDED = [("REV 1/2\" rounded hex", 12.7, 13.75, "inch")]    # docs.revrobotics.com
SQRT3 = math.sqrt(3.0)
SQRT2 = math.sqrt(2.0)
BAR_FIT = HEX_FIT                   # a hex or metal square bar's fit (0.93.0)

# Square bar (0.93.0). Metal: EN 10278 bright square bar h11, as hex. Wood
# (square dowels and boards, nominal = actual): the hole SQUARE_WOOD_LOOSE
# over nominal across flats. Presets only — any AF to SQUARE_MAX_AF.
SQUARE_FIT_SOURCE = "EN 10278 square bar h11, H11 hole (zones: ISO 286-2)"
SQUARE_WOOD_SOURCE = "Wood stock: the hole 0.4 mm over nominal across flats (no standard)"
SQUARE_MAX_AF = 80.0
SQUARE_SERIES = ("metric", "inch", "wood")
SQUARE_WOOD_LOOSE = 0.4             # mm across flats, the hole only
SQUARE_EAR_MIN, SQUARE_EAR_SHARE = 0.5, 0.04    # an ear's radius: max(0.5 mm, 4 % of AF)
SQUARE_METRIC = [6, 8, 10, 12, 14, 16, 20, 25]
SQUARE_INCH = [("1/4", 0.25), ("5/16", 0.3125), ("3/8", 0.375), ("1/2", 0.5), ("5/8", 0.625),
               ("3/4", 0.75), ("1", 1.0)]
SQUARE_WOOD = [("1/4", 0.25, ""), ("3/8", 0.375, ""), ("1/2", 0.5, ""), ("3/4", 0.75, "a 1× board"),
               ("1", 1.0, ""), ("1-1/2", 1.5, "2×2 lumber")]
SQUARE_DEFAULT = ("inch", 12.7)     # ½" metal (the owner's Q2)
_GLYPH = {"1/4": "¼", "3/8": "⅜", "1/2": "½", "5/8": "⅝", "3/4": "¾", "1-1/2": "1½"}
# The page's words, as the owner approved them (plan §5, "texts ok").
SQUARE_TEXTS = {
    "option": "Square bar",
    "af_label": "Square Across Flats",
    "af_help": "The bar's width, flat to flat. Wood is rarely its nominal size: a ¾ in board is about 19 mm, "
               "so measure yours.",
    "stock_label": "Stock",
    "stock": {"metric": "Metal (mm)", "inch": "Metal (inch)", "wood": "Wood (0.4 mm looser)"},
    "relief_label": "Corner relief",
    "relief_help": "Small round notches at the hole's corners, so a sharp-cornered bar seats all the way. "
                   "A printed hole's corners come out slightly rounded.",
    "rounded_label": "Rounded corners",
    "corner_r_label": "Corner Radius",
    "corner_r_help": "The bar's corner radius; the hole follows it.",
    "rings_note": "Retaining rings are for round grooves: hold a square bar with set screws or a shaft collar.",
}


def square_ear(af: float) -> float:
    """The corner relief's radius for a square bar `af` across flats."""
    return max(SQUARE_EAR_MIN, SQUARE_EAR_SHARE * af)


def square_preset_name(series: str, af: float) -> str:
    """A stock size as the page names it: `½" (12.7 mm)`, `¾" wood (19.05 mm,
    a 1× board)`, `12 mm`."""
    if series == "metric":
        return f"{af:g} mm"
    rows = SQUARE_WOOD if series == "wood" else [(n, i, "") for n, i in SQUARE_INCH]
    for name, inch, note in rows:
        if abs(inch * 25.4 - af) < 1e-6:
            mm = round(inch * 25.4, 4)
            inner = f"{mm:g} mm" + (f", {note}" if note else "")
            return f'{_GLYPH.get(name, name)}"' + (" wood" if series == "wood" else "") + f" ({inner})"
    return f"{af:g} mm" + (" wood" if series == "wood" else "")


def _form_diameter(m: float, z: int, pressure: float) -> float:
    """D_Fe max: the external spline's form diameter at the h fit (es_v = 0),
    2 √((D_b/2)² + (D/2 sin α − h_s / sin α)²), h_s the form tooth height."""
    a = math.radians(pressure)
    root = "flat" if pressure == 30 else "fillet"
    hs = INVOLUTE[(pressure, root)][1] * m
    d, db = m * z, m * z * math.cos(a)
    return 2 * math.hypot(db / 2, d / 2 * math.sin(a) - hs / math.sin(a))


def involute_minor(m: float, z: int, pressure: float) -> float:
    """The internal minor diameter D_ii min = D_Fe max + 2 c_F."""
    return _form_diameter(m, z, pressure) + 2 * FORM_CLEARANCE * m


def involute_tolerance(m: float, z: int, cls: int = INVOLUTE_CLASS) -> float:
    """T + λ in mm: the total tolerance on space width / tooth thickness."""
    d, w = m * z, math.pi * m / 2
    i1 = 0.45 * d ** (1 / 3) + 0.001 * d
    i2 = 0.45 * w ** (1 / 3) + 0.001 * w
    factor = {4: 1.0, 5: 1.6, 6: 2.5, 7: 4.0}[cls]
    return factor * (10 * i1 + 40 * i2) / 1000.0


@dataclass(frozen=True)
class Spline:
    kind: str                  # straight / involute
    n: int                     # slots (straight) or teeth (involute)
    minor: float               # mm: the hole's smallest diameter (tooth tips / centring)
    major: float               # mm: the hole's largest diameter (slot bottoms / roots)
    width: float = 0.0         # straight: slot width B
    module: float = 0.0        # involute
    pressure: float = 30.0
    root: str = "flat"
    series: str = ""           # hex bar: "metric" / "inch" — which retaining rings; square: the stock
    corner_r: float = 0.0      # square bar: the stock's corner radius (0: sharp)
    relief: bool = False       # square bar: ears on the hole's sharp corners

    @property
    def pitch_diameter(self) -> float:
        return self.module * self.n

    @property
    def rounded(self) -> bool:
        """A hex bar whose corners are turned to a circle (major < sharp), or
        a square bar with radiused corners."""
        if self.kind == "square":
            return self.corner_r > 0
        return self.kind == "hex" and self.major < self.minor * 2 / SQRT3 - 1e-6

    def label(self) -> str:
        if self.kind == "straight":
            return f"{self.n} × {self.minor:g} × {self.major:g} (B {self.width:g})"
        if self.kind == "hex":
            af = self.minor
            name = next((f'{f}"' for f, inch in HEX_INCH if abs(inch * 25.4 - af) < 1e-6), None)
            size = f"hex {name} ({af:g} mm AF)" if name else f"hex {af:g} mm AF"
            return size + (f", rounded Ø{self.major:g}" if self.rounded else "")
        if self.kind == "square":
            af = self.minor
            name = next((f'{_GLYPH.get(f, f)}"' for f, inch in SQUARE_INCH + [r[:2] for r in SQUARE_WOOD]
                         if abs(inch * 25.4 - af) < 1e-6), None)
            out = f"square {name} ({af:g} mm AF)" if name else f"square {af:g} mm AF"
            out += ", wood fit" if self.series == "wood" else ""
            out += ", corner relief" if self.relief else ""
            return out + (f", corner radius {self.corner_r:g} mm" if self.corner_r > 0 else "")
        return f"m {self.module:g} × {self.n}T, {self.pressure:g}° {self.root} root"


def straight(n: int, d: float, D: float, b: float) -> Spline:
    if n < 3:
        raise ValueError("a straight-sided spline needs at least 3 slots")
    if not 0 < d < D:
        raise ValueError("the spline's major diameter must be larger than its minor")
    if not 0 < b < d * math.sin(math.pi / n):
        raise ValueError(f"{n} slots {b:g} mm wide don't fit round a {d:g} mm minor diameter")
    return Spline("straight", n, d, D, width=b)


def involute(m: float, z: int, pressure: float = 30.0, root: str = "flat") -> Spline:
    key = (pressure, root if pressure == 30 else "fillet")
    if key not in INVOLUTE:
        raise ValueError("pressure angle must be 30°, 37.5° or 45°")
    if m <= 0:
        raise ValueError("the spline module must be more than 0")
    if not 6 <= z <= 100:
        raise ValueError("an involute spline has 6 to 100 teeth")
    k_major = INVOLUTE[key][0]
    return Spline("involute", z, involute_minor(m, z, pressure), m * (z + k_major), module=m,
                  pressure=pressure, root=key[1])


def hex_bar(af: float, ac: float | None = None, series: str = "metric") -> Spline:
    """A hex bar: across flats `af` (mm); `ac` its across-corners diameter
    when the corners are rounded (None: sharp, af / cos 30°)."""
    if series not in HEX_SERIES:
        raise ValueError("a hex bar's rings are metric (DIN 471) or inch (SH / 5100)")
    if not 0 < af <= HEX_MAX_AF:
        raise ValueError(f"a hex bar is up to {HEX_MAX_AF:g} mm across flats (EN 10278 h11)")
    sharp = af * 2 / SQRT3
    if ac is None or ac >= sharp - 1e-6:
        ac = sharp
    elif ac <= af + 1e-6:
        raise ValueError(f"rounded corners must be wider than the {af:g} mm across flats")
    return Spline("hex", 6, af, ac, series=series)


def square_bar(af: float, corner_r: float = 0.0, series: str = "inch", relief: bool | None = None) -> Spline:
    """A square bar `af` across flats (mm). `series`: "metric" / "inch" metal
    or "wood" (the wood fit). `corner_r`: the stock's corner radius (0:
    sharp). `relief` (default: on for sharp stock): an ear on each of the
    hole's corners, radius square_ear(af); never with rounded corners."""
    if series not in SQUARE_SERIES:
        raise ValueError("a square bar's stock is metal (mm), metal (inch) or wood")
    if not 0 < af <= SQUARE_MAX_AF:
        raise ValueError(f"a square bar is up to {SQUARE_MAX_AF:g} mm across flats")
    if corner_r < 0:
        raise ValueError("a square bar's corner radius can't be negative")
    if corner_r >= af / 2:
        raise ValueError(f"the corner radius must be under half the {af:g} mm across flats")
    if relief is None:
        relief = corner_r == 0
    if relief and corner_r > 0:
        raise ValueError("corner relief is for sharp corners: a rounded bar's hole follows its radius")
    ear = square_ear(af) if relief else 0.0
    if relief and ear >= af / 2:
        raise ValueError(f"a {af:g} mm square bar is too small for corner relief")
    reach = SQRT2 * (af / 2 - corner_r) + corner_r + ear
    return Spline("square", 4, af, 2 * reach, series=series, corner_r=corner_r, relief=relief)


def basis(sp: Spline) -> dict[str, tuple[str, str]]:
    """Which figures are the standard's, and which are approximate:
    {"major": (STD/SEC/EST, source), "minor": (...)}."""
    if sp.kind == "straight":
        return {"major": (STD, ISO14_SOURCE), "minor": (STD, ISO14_SOURCE)}
    if sp.kind == "hex":
        return {"major": (STD, HEX_FIT_SOURCE), "minor": (STD, HEX_FIT_SOURCE)}
    if sp.kind == "square":
        b = (EST, SQUARE_WOOD_SOURCE) if sp.series == "wood" else (STD, SQUARE_FIT_SOURCE)
        return {"major": b, "minor": b}
    return {"major": (STD, INVOLUTE_SOURCES[STD]), "minor": (STD, INVOLUTE_SOURCES[STD])}


def presets() -> dict:
    """The page's choices: ISO 14's series, ISO 4156's modules, hex bar stock."""
    return {"straight": {"light": ISO14_LIGHT, "medium": ISO14_MEDIUM, "source": ISO14_SOURCE},
            "involute": {"modules": {str(k): v for k, v in MODULES.items()},
                         "pressure_angles": [30, 37.5, 45]},
            "hex": {"metric": HEX_METRIC,
                    "inch": [[name, round(inch * 25.4, 4)] for name, inch in HEX_INCH],
                    "rounded": [list(r) for r in HEX_ROUNDED], "fit": HEX_FIT_SOURCE},
            # 0.93.0: each size [name, mm, the page's name]
            "square": {"metric": [[f"{a:g}", float(a), square_preset_name("metric", a)] for a in SQUARE_METRIC],
                       "inch": [[n, round(i * 25.4, 4), square_preset_name("inch", i * 25.4)]
                                for n, i in SQUARE_INCH],
                       "wood": [[n, round(i * 25.4, 4), square_preset_name("wood", i * 25.4)]
                                for n, i, _ in SQUARE_WOOD],
                       "default": f"{SQUARE_DEFAULT[0]}:{SQUARE_DEFAULT[1]:g}", "max_af": SQUARE_MAX_AF,
                       "wood_loose": SQUARE_WOOD_LOOSE, "ear": [SQUARE_EAR_MIN, SQUARE_EAR_SHARE],
                       "fit": SQUARE_FIT_SOURCE, "wood_fit": SQUARE_WOOD_SOURCE, "texts": SQUARE_TEXTS}}


# ── Outlines ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Profile:
    """One part of a spline pair as it's drawn: the inner circle (the hole's
    lands / the shaft's roots), the outer circle (the hole's slot bottoms /
    the shaft's tips), and the width of a slot or tooth (straight) or of a
    space or tooth on the pitch circle (involute). A hole's space and a
    shaft's tooth of the same width have the same outline."""
    kind: str
    n: int
    inner: float           # diameter
    outer: float           # diameter
    width: float
    module: float = 0.0
    pressure: float = 30.0
    corner_r: float = 0.0      # square: each corner's radius (0: sharp)
    relief: float = 0.0        # square: each sharp corner's ear radius (0: none)


def _hex_profile(sp: Spline, zone: str) -> Profile:
    """A hex bar's hole (H11) or bar (h11), each size at the middle of its zone;
    sharp corners stay sharp."""
    from . import iso286
    af = sp.minor + iso286.middle(sp.minor, zone)
    ac = sp.major + iso286.middle(sp.major, zone) if sp.rounded else af * 2 / SQRT3
    return Profile("hex", 6, af, ac, 0.0)


def _square_profile(sp: Spline, part: str) -> Profile:
    """A square bar's hole or bar: metal at the middle of H11 / h11; wood, the
    hole SQUARE_WOOD_LOOSE over nominal and the bar nominal. A rounded
    corner follows the flats (its radius grows or shrinks with them); the
    ears are the hole's alone, centred on its sharp corners."""
    from . import iso286
    if sp.series == "wood":
        af = sp.minor + (SQUARE_WOOD_LOOSE if part == "hole" else 0.0)
    else:
        af = sp.minor + iso286.middle(sp.minor, BAR_FIT[part])
    rc = max(0.0, sp.corner_r + (af - sp.minor) / 2) if sp.corner_r > 0 else 0.0
    ear = square_ear(sp.minor) if sp.relief and part == "hole" else 0.0
    reach = SQRT2 * (af / 2 - rc) + rc + ear
    return Profile("square", 4, af, 2 * reach, 0.0, corner_r=rc, relief=ear)


def hole(sp: Spline) -> Profile:
    """The bore at the default fit (the middle of each tolerance zone)."""
    if sp.kind == "hex":
        return _hex_profile(sp, HEX_FIT["hole"])
    if sp.kind == "square":
        return _square_profile(sp, "hole")
    if sp.kind == "straight":
        from . import iso286
        z = ISO14_FIT["hole"]
        return Profile("straight", sp.n, sp.minor + iso286.middle(sp.minor, z["d"]),
                       sp.major + iso286.middle(sp.major, z["D"]),
                       sp.width + iso286.middle(sp.width, z["B"]))
    t = involute_tolerance(sp.module, sp.n)
    return Profile("involute", sp.n, sp.minor, sp.major, math.pi * sp.module / 2 + t / 2,
                   sp.module, sp.pressure)


def shaft(sp: Spline) -> Profile:
    """The mating shaft at the default fit."""
    if sp.kind == "hex":
        return _hex_profile(sp, HEX_FIT["shaft"])
    if sp.kind == "square":
        return _square_profile(sp, "shaft")
    if sp.kind == "straight":
        from . import iso286
        z = ISO14_FIT["shaft"]
        return Profile("straight", sp.n, sp.minor + iso286.middle(sp.minor, z["d"]),
                       sp.major + iso286.middle(sp.major, z["D"]),
                       sp.width + iso286.middle(sp.width, z["B"]))
    k = INVOLUTE[(sp.pressure, sp.root)]
    t = involute_tolerance(sp.module, sp.n)
    return Profile("involute", sp.n, sp.module * (sp.n - k[4]), sp.module * (sp.n + k[3]),
                   math.pi * sp.module / 2 - t / 2, sp.module, sp.pressure)


def fit_source(sp: Spline) -> str:
    if sp.kind == "hex":
        return HEX_FIT_SOURCE
    if sp.kind == "square":
        return SQUARE_WOOD_SOURCE if sp.series == "wood" else SQUARE_FIT_SOURCE
    return (ISO14_FIT_SOURCE if sp.kind == "straight"
            else f"ISO 4156-1:2005 H/h, tolerance class {INVOLUTE_CLASS}")


def _hex_path(pr: Profile) -> list[Segment]:
    """Six flats pr.inner apart, the first facing +x; where pr.outer is under
    the sharp corners, each corner an arc on that circle."""
    a, R = pr.inner / 2, pr.outer / 2
    sharp = R >= a * 2 / SQRT3 - 1e-9
    d = math.pi / 6 if sharp else math.acos(a / R)     # half the angle a flat spans
    rc = a * 2 / SQRT3 if sharp else R
    out: list[Segment] = []
    for k in range(6):
        c = k * math.pi / 3                            # the flat's normal
        p0 = (rc * math.cos(c - d), rc * math.sin(c - d))
        p1 = (rc * math.cos(c + d), rc * math.sin(c + d))
        out.append(Line(p0, p1))
        if not sharp:
            out.append(Arc((0.0, 0.0), R, c + d, math.pi / 3 - 2 * d))
    return out


def _square_path(pr: Profile) -> list[Segment]:
    """Four flats pr.inner apart, the first facing +x, counter-clockwise. Each
    corner: sharp; an arc of pr.corner_r tangent to both flats; or (relief)
    a 270° arc of pr.relief round the sharp corner, the flats stopping that
    short of it."""
    a, rc, ear = pr.inner / 2, pr.corner_r, pr.relief
    cut = rc or ear                                     # how far short of the corner each flat stops

    def rot(p, k):
        c, s = ((1, 0), (0, 1), (-1, 0), (0, -1))[k]
        return (p[0] * c - p[1] * s, p[0] * s + p[1] * c)

    out: list[Segment] = []
    for k in range(4):
        q = k * math.pi / 2                             # the flat's normal
        out.append(Line(rot((a, -a + cut), k), rot((a, a - cut), k)))
        if rc > 0:
            out.append(Arc(rot((a - rc, a - rc), k), rc, q, math.pi / 2))
        elif ear > 0:
            out.append(Arc(rot((a, a), k), ear, q - math.pi / 2, 3 * math.pi / 2))
    return out


def _straight_path(sp: Profile) -> list[Segment]:
    """Inner circle between the slots / teeth; each two radial-parallel walls
    and its end on the outer circle."""
    r, R, h = sp.inner / 2, sp.outer / 2, sp.width / 2
    a_in = math.asin(h / r)                  # half-angle of a slot mouth on the minor circle
    a_out = math.asin(h / R)                 # … and of its bottom on the major circle
    step = 2 * math.pi / sp.n
    out: list[Segment] = []
    for k in range(sp.n):
        c = k * step
        p_in_lo = (r * math.cos(c - a_in), r * math.sin(c - a_in))
        p_out_lo = (R * math.cos(c - a_out), R * math.sin(c - a_out))
        p_out_hi = (R * math.cos(c + a_out), R * math.sin(c + a_out))
        p_in_hi = (r * math.cos(c + a_in), r * math.sin(c + a_in))
        out.append(Line(p_in_lo, p_out_lo))
        out.append(Arc((0.0, 0.0), R, c - a_out, 2 * a_out))
        out.append(Line(p_out_hi, p_in_hi))
        out.append(Arc((0.0, 0.0), r, c + a_in, step - 2 * a_in))   # land to the next slot
    return out


def _inv(a):
    return math.tan(a) - a


def _involute_point(rb, t, sign, c0):
    """Point on the involute of the base circle rb at roll parameter t, turned
    to start at polar angle c0 on the base circle, unwinding in `sign`."""
    x = rb * (math.cos(t) + t * math.sin(t))
    y = rb * (math.sin(t) - t * math.cos(t))
    ang = math.atan2(y, x) * sign + c0
    return (math.hypot(x, y) * math.cos(ang), math.hypot(x, y) * math.sin(ang))


def _arc3(p0, p1, p2):
    """The circle through three points, as an Arc from p0 through p1 to p2."""
    ax, ay = p0
    bx, by = p1
    cx, cy = p2
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)
    s1 = math.remainder(a1 - a0, 2 * math.pi)
    s2 = math.remainder(a2 - a1, 2 * math.pi)
    return Arc((ux, uy), r, a0, s1 + s2)


def _flank_arcs(point_at, t0, t1, depth=0) -> list[Arc]:
    """Circular arcs through the curve point_at(t), t0..t1, each within
    FLANK_TOL of it (checked at the quarter points), split until they are."""
    tm = (t0 + t1) / 2
    arc = _arc3(point_at(t0), point_at(tm), point_at(t1))
    worst = 0.0
    for f in (0.25, 0.75, 0.125, 0.875):
        p = point_at(t0 + f * (t1 - t0))
        worst = max(worst, abs(math.dist(p, arc.center) - arc.radius))
    if worst <= FLANK_TOL or depth > 8:
        return [arc]
    return _flank_arcs(point_at, t0, tm, depth + 1) + _flank_arcs(point_at, tm, t1, depth + 1)


def _involute_path(sp: Profile) -> list[Segment]:
    """Spaces (a hole) or teeth (a shaft) round the pitch circle, sp.width
    wide there, from the inner circle to the outer; each flank an involute of
    the base circle. (A hole's space and a shaft's tooth are the same shape.)"""
    m, z, alpha = sp.module, sp.n, math.radians(sp.pressure)
    rp = m * z / 2
    rb = rp * math.cos(alpha)
    r_min, r_maj = sp.inner / 2, sp.outer / 2
    half_space = sp.width / 2 / rp                   # half the space's angle at the pitch circle
    phi_p = _inv(alpha)
    step = 2 * math.pi / z

    def roll(r):                                    # involute roll parameter at radius r
        r = max(r, rb)
        return math.sqrt((r / rb) ** 2 - 1)

    t_lo, t_hi = roll(max(r_min, rb)), roll(r_maj)
    out: list[Segment] = []
    for k in range(z):
        c = k * step
        c_right = c - half_space - phi_p
        c_left = c + half_space + phi_p
        right = lambda t, c0=c_right: _involute_point(rb, t, +1, c0)   # noqa: E731
        left = lambda t, c0=c_left: _involute_point(rb, t, -1, c0)     # noqa: E731
        up = _flank_arcs(right, t_lo, t_hi)              # tip → root on the right
        down = [a.reversed() for a in reversed(_flank_arcs(left, t_lo, t_hi))]
        if r_min < rb:                                   # below the base circle: radial line
            p0 = (r_min * math.cos(c_right), r_min * math.sin(c_right))
            out.append(Line(p0, up[0].start))
        out += up
        a_r = math.atan2(up[-1].end[1], up[-1].end[0])
        a_l = math.atan2(down[0].start[1], down[0].start[0])
        out.append(Arc((0.0, 0.0), r_maj, a_r, math.remainder(a_l - a_r, 2 * math.pi)))
        out += down
        if r_min < rb:
            p1 = (r_min * math.cos(c_left), r_min * math.sin(c_left))
            out.append(Line(down[-1].end, p1))
        # The internal tooth's tip, on the minor circle, to the next space.
        e = out[-1].end
        nxt_right = c + step - half_space - phi_p
        start_next = (_involute_point(rb, t_lo, +1, nxt_right) if r_min >= rb
                      else (r_min * math.cos(nxt_right), r_min * math.sin(nxt_right)))
        a0 = math.atan2(e[1], e[0])
        a1 = math.atan2(start_next[1], start_next[0])
        out.append(Arc((0.0, 0.0), r_min, a0, math.remainder(a1 - a0, 2 * math.pi) % (2 * math.pi)))
    return out


def outline(pr: Profile) -> list[Segment]:
    if pr.kind == "hex":
        return _hex_path(pr)
    if pr.kind == "square":
        return _square_path(pr)
    return _straight_path(pr) if pr.kind == "straight" else _involute_path(pr)


def path(sp: Spline) -> list[Segment]:
    """The hole's outline at the default fit: exact lines and arcs, closed,
    counter-clockwise."""
    return outline(hole(sp))


def shaft_path(sp: Spline) -> list[Segment]:
    """The mating shaft's outline at the default fit."""
    return outline(shaft(sp))


def printed(points: list[Point], offset: float, hole: bool) -> list[Point]:
    """3D-print compensation on a sampled outline: a hole grows by `offset`,
    a shaft shrinks by it (a perpendicular offset, mitred corners). For the
    printed parts only — drawings and STEP stay nominal."""
    if offset <= 0:
        return points
    from shapely.geometry import Polygon
    grown = Polygon(points).buffer(offset if hole else -offset, join_style=2, mitre_limit=4.0)
    if grown.geom_type != "Polygon":
        grown = max(grown.geoms, key=lambda g: g.area)
    pts = list(grown.exterior.coords)[:-1]
    return pts if Polygon(pts).exterior.is_ccw else pts[::-1]

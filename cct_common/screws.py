"""
screws.py — screw sizes and the holes 3D-printed parts need for them,
shared by the CCT tools (E-Box Designer's standoffs, tabs and cap screws;
Timing Pulleys' hub set screws).

    from cct_common import screws

    m3 = screws.get("M3")
    screws.self_tap_diameter(m3, engagement_percent=50)   # 2.730 mm bore
    screws.hole("M3", engagement_percent=50)              # {"shape": "circle", "diameter": 2.73}
    screws.clearance_diameter(m3)                         # 3.4 (ISO 273 medium fit)
    screws.nut("M5")                                      # (8.0, 4.0) hex nut across flats, height

    screws.hex_hole_outline(3.28)                         # a hex hole's corners, corner-up
    screws.set_screw_angles(2, hex_bar=True)              # [0, 2π/3]: both on flats
    screws.hub_hole_too_big(part="Pulley 1", size="M8", hold="thread", bore_mm=6.35,
                            hub_od_mm=16, round_bore=True, engagement_percent=50)
                                     # HoleTooBig(message, hole_mm, limit_mm, fix_size="M6")

Sizes and diameters live here, and two rules every hub with set screws
shares: which way a hex hole stands (`hex_hole_outline`, corner along the
part's axis, as small_step's STEP cuts it) and where a second screw goes
(`set_screw_angles`). Cutting the hole into a part — the cutter, its
placement, how the mesh or solid is built — stays in each app, and so does
print compensation (each app grows holes by its own offset at export
time). `cct_common.checks.hex_hole` checks an app's STL hole against its
STEP's, since the two are built by different code.

Sizes: ISO metric coarse M2–M10 and UNC #2-56 to 1/4-20, plus UNF #10-32
(0.97.0: the FRC motors' faces, Kraken, Falcon, NEO; MotorMountWebApp's
D-12), which get() and nut() find but ALL_SIZES doesn't list, so no app's
size menu changes until the app offers it. Moved here from
E-Box Designer's geometry/thread_table.py (which now re-exports this, limited
to the sizes it offers) so every tool sizes a screw hole the same way.

Sources, rounded to 3 decimal places:
  major / minor  ISO 724 (metric: minor = basic internal minor D1 = d - 1.0825 P);
                 ASME B1.1 basic minor diameter (UNC); UNF #10-32: Machinery's
                 Handbook 27th ed., Table 4b (UNF basic dimensions), d3 (Ref.)
                 0.1528", the column the UNC rows match (#10-24's 0.1389")
  pan head       ISO 7045 dk, k (metric); ASME B18.6.3 (UNC)
  flat head      ISO 7046-1 dk THEORETICAL max (metric) — the sharp-corner cone
                 diameter a countersink pocket must accept; ASME B18.6.3 Type I (UNC)
  clearance      ISO 273 medium fit (metric); UNC interpolated from ISO 273's
                 deltas (no direct equivalent)
  nut            DIN 934 hex nut, across flats and height (metric); ASME
                 B18.6.3 square/hex machine-screw nut (UNC)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Union

# One countersink cone half-angle for every size: metric's 90° included and
# UNC's 82° are close enough for printed parts that a per-size angle isn't
# worth a column.
COUNTERSINK_HALF_ANGLE_DEG = 45.0

# A size with no table entry: the hole diameter is given directly (a
# heat-set insert, an odd screw). Everywhere a real size would supply a
# diameter, the override does.
CUSTOM = "Custom"

# A screw that passes through (it threads into something beyond): a plain
# round hole this much bigger than the thread's outer diameter.
THROUGH_HOLE_MARGIN = 0.05

# A boss (a post a self-tapping screw goes into) this many times the
# screw's outer diameter: common boss-design guidance for enough wall.
AUTO_BOSS_OD_RATIO = 2.5


@dataclass(frozen=True)
class ThreadSize:
    name: str               # "M3", "#6-32"
    major_diameter: float   # mm, the thread's outer diameter
    minor_diameter: float   # mm, its root diameter
    heads: dict             # {"pan": (od_mm, height_mm), "flat": od_mm}
    clearance_diameter: float = 0.0            # mm, plain clearance hole
    nut: Optional[tuple] = None                # (across_flats_mm, height_mm)


METRIC_COARSE: dict[str, ThreadSize] = {
    "M2":   ThreadSize("M2",   2.0,  1.567, {"pan": (4.0, 1.6),  "flat": 4.4},  2.4,  (4.0, 1.6)),
    "M2.5": ThreadSize("M2.5", 2.5,  2.013, {"pan": (5.0, 2.1),  "flat": 5.5},  2.9,  (5.0, 2.0)),
    "M3":   ThreadSize("M3",   3.0,  2.459, {"pan": (5.6, 2.4),  "flat": 6.3},  3.4,  (5.5, 2.4)),
    "M4":   ThreadSize("M4",   4.0,  3.242, {"pan": (8.0, 3.1),  "flat": 9.4},  4.5,  (7.0, 3.2)),
    "M5":   ThreadSize("M5",   5.0,  4.134, {"pan": (9.5, 3.7),  "flat": 10.4}, 5.5,  (8.0, 4.0)),
    "M6":   ThreadSize("M6",   6.0,  4.917, {"pan": (12.0, 4.6), "flat": 12.6}, 6.6,  (10.0, 5.0)),
    "M8":   ThreadSize("M8",   8.0,  6.647, {"pan": (16.0, 6.0), "flat": 17.3}, 9.0,  (13.0, 6.5)),
    "M10":  ThreadSize("M10", 10.0,  8.376, {"pan": (20.0, 7.5), "flat": 20.0}, 11.0, (17.0, 8.0)),
}

UNC: dict[str, ThreadSize] = {
    "#2-56":  ThreadSize("#2-56",  2.184, 1.595, {"pan": (4.1, 1.4),  "flat": 4.17}, 2.6, (4.763, 1.588)),
    "#4-40":  ThreadSize("#4-40",  2.845, 2.088, {"pan": (5.3, 1.8),  "flat": 5.72}, 3.3, (6.350, 2.381)),
    "#6-32":  ThreadSize("#6-32",  3.505, 2.533, {"pan": (6.5, 2.2),  "flat": 7.09}, 4.0, (7.938, 2.778)),
    "#8-32":  ThreadSize("#8-32",  4.166, 3.193, {"pan": (7.7, 2.6),  "flat": 8.48}, 4.7, (8.731, 3.175)),
    "#10-24": ThreadSize("#10-24", 4.826, 3.528, {"pan": (8.9, 3.0),  "flat": 9.88}, 5.4, (9.525, 3.175)),
    "1/4-20": ThreadSize("1/4-20", 6.350, 4.793, {"pan": (12.5, 4.4), "flat": 12.5}, 7.0, (11.113, 5.556)),
}

ALL_SIZES: dict[str, ThreadSize] = {**METRIC_COARSE, **UNC}

# UNF: the head, clearance and nut are the #10 size's, as #10-24's (ASME B18.6.3
# sizes them by the screw's number, not its pitch).
UNF: dict[str, ThreadSize] = {
    "#10-32": ThreadSize("#10-32", 4.826, 3.881, {"pan": (8.9, 3.0), "flat": 9.88}, 5.4, (9.525, 3.175)),
}
_BY_NAME: dict[str, ThreadSize] = {**ALL_SIZES, **UNF}

Size = Union[str, ThreadSize]


def get(name: Size) -> ThreadSize:
    if isinstance(name, ThreadSize):
        return name
    try:
        return _BY_NAME[name]
    except KeyError:
        raise ValueError(f"unknown screw size {name!r}; known sizes: {sorted(_BY_NAME)}") from None


def major_diameter(size: Size, override: float = 0.0) -> float:
    """The screw's outer diameter; for CUSTOM, the override stands in."""
    if size == CUSTOM:
        return override
    return get(size).major_diameter


# ── holes ─────────────────────────────────────────────────────────────────

def self_tap_diameter(size: Size, engagement_percent: float) -> float:
    """A round hole the screw cuts its own thread into: 0% is the thread's
    outer diameter (no grip), 100% its root diameter (full thread depth)."""
    s = get(size)
    return s.major_diameter - engagement_percent / 100.0 * (s.major_diameter - s.minor_diameter)


def hex_flats(size: Size, flat_percent: float) -> float:
    """A hexagonal self-tapping hole: across-flats as a percentage of the
    outer diameter (the screw grips on the flats, the corners give the
    plastic somewhere to go)."""
    return get(size).major_diameter * flat_percent / 100.0


def hole(size: Size, *, shape: str = "round", engagement_percent: float = 0.0,
         hex_flat_percent: float = 0.0, override: float = 0.0) -> dict:
    """The self-tapping hole for `size`: {"shape": "circle", "diameter"} or
    {"shape": "hex", "flats"}. A nonzero `override` is always a round hole
    of that diameter (a known fastener such as a heat-set insert, which is
    round), and is the only size a CUSTOM screw has."""
    if override > 0:
        return {"shape": "circle", "diameter": override}
    if shape == "round":
        return {"shape": "circle", "diameter": self_tap_diameter(size, engagement_percent)}
    if shape == "hex":
        return {"shape": "hex", "flats": hex_flats(size, hex_flat_percent)}
    raise ValueError(f"unknown hole shape {shape!r}")


def clearance_diameter(size: Size) -> float:
    """A plain hole the screw passes through with room (ISO 273 medium fit)."""
    return get(size).clearance_diameter


def through_hole_diameter(size: Size, override: float = 0.0) -> float:
    """A close pass-through hole: the outer diameter plus THROUGH_HOLE_MARGIN
    of it — tighter than clearance_diameter, for a screw that must stay
    centred (it threads into a matching hole just beyond). A nonzero
    override is used as is."""
    if override > 0:
        return override
    return get(size).major_diameter * (1.0 + THROUGH_HOLE_MARGIN)


def auto_boss_od(size: Size, override: float = 0.0) -> float:
    """A boss's outer diameter for this screw (AUTO_BOSS_OD_RATIO x its outer
    diameter; for CUSTOM, x the override)."""
    return AUTO_BOSS_OD_RATIO * major_diameter(size, override)


def nut(size: Size) -> tuple:
    """(across_flats_mm, height_mm) of the hex nut for this size."""
    s = get(size)
    if s.nut is None:
        raise ValueError(f"no nut size for {s.name}")
    return s.nut


# ── set screws in a hub ───────────────────────────────────────────────────

def hex_hole_outline(flats: float, grow: float = 0.0) -> list:
    """A hex self-tapping hole's six corners, in the hole's own cross-section,
    as (across, along) pairs: `along` runs with the part's axis (the hub's
    length, the print's layer direction), `across` round the hub, square to
    both it and the hole's axis.

    The hex stands corner-up: one corner points along the part's axis (+along),
    flats face ±across. That is how small_step's STEP cuts it
    (`--screw-hole hex`), and it prints without support with the part
    upright: the hole's roof is a 60° peak, not a flat bridge. An app's STL
    and STEP must agree; `checks.hex_hole` compares them.

    `grow` offsets every flat outward by that much (3D-print compensation): a
    true offset, so across-flats grows by 2·grow and each corner by
    2·grow/√3."""
    if flats <= 0:
        raise ValueError(f"a hex hole needs flats > 0, not {flats}")
    r = (flats / 2 + grow) * 2 / math.sqrt(3)              # corner radius
    return [(r * math.cos(math.pi / 2 + k * math.pi / 3), r * math.sin(math.pi / 2 + k * math.pi / 3))
            for k in range(6)]


def set_screw_angles(count: int, *, nut: bool = False, hex_bar: bool = False) -> list:
    """Where a hub's set screws point, in radians round the part's axis from
    the first (which an app puts over its key or flat). A second screw goes
    90° round, so the two push the shaft into one side; 180° with captured
    nuts (the pockets need the room); on a hex bar 120°, the next-but-one
    flat (90° would be a corner) — 180° with nuts is a flat too. A square bar
    (0.93.0) takes the default: 90° and 180° are both flats (one faces +x).
    Timing Pulleys' ADR-018, kept by every hub app since."""
    if count < 1:
        return []
    if count == 1:
        return [0.0]
    if count > 2:
        raise ValueError(f"at most two set screws, not {count}")
    return [0.0, math.pi if nut else (2 * math.pi / 3 if hex_bar else math.pi / 2)]


# ── a hub's screw hole too big to drill (owner, 2026-10-30) ───────────────

# small_step drills a hub's screw only while the hole's reach (a round hole's
# radius, a hex hole's corner) is under DRILL_SHARE of the smaller of the
# bore's radius and the hub's, and refuses the STEP past it (ss-pulley
# rules::screw_too_big, gap 57). Measured on small_step 0.18.1, a Ø6.35 bore
# in a Ø16 hub: round Ø6.032 builds, Ø6.033 is refused; hex 5.223 across
# flats builds, 5.225 is refused.
DRILL_SHARE = 0.95
WELD_TOL = 1e-4                   # small_step's: the hole it suggests is this much under
HOLDS = ("thread", "nut", "insert")


@dataclass(frozen=True)
class HoleFix:
    """One Auto-fix option for HoleTooBig (0.58.0), for the app to put in its
    own fields: kind "size", a smaller screw held the same way (value its
    size); kind "hold", the same size held another way (value "thread" or
    "nut")."""
    kind: str
    value: str


@dataclass(frozen=True)
class HoleTooBig:
    message: str                  # the warning, the owner's words (2026-10-30)
    hole_mm: float                # the hole as small_step measures it (a hex hole across its corners)
    limit_mm: float               # the hole must stay under this
    fix_size: Optional[str]       # the Auto-fix: a smaller screw of the same kind that fits, else None
    fixes: tuple = ()             # up to three HoleFix options, in the order to offer them (0.58.0)


def hub_screw_hole(size: Size, hold: str, *, hole_mm: float = 0.0, shape: str = "round",
                   engagement_percent: float = 0.0, hex_flat_percent: float = 0.0) -> dict:
    """The hole a hub's screw needs, by how it holds (Timing Pulleys' ADR-013):
    thread, the self-tapping hole (`hole`); nut, the clearance hole; insert,
    the hole entered (`hole_mm`), as for any CUSTOM screw."""
    if hold not in HOLDS:
        raise ValueError(f"unknown screw hold {hold!r}; one of {HOLDS}")
    if size == CUSTOM or hold == "insert":
        return {"shape": "circle", "diameter": hole_mm}
    if hold == "nut":
        return {"shape": "circle", "diameter": clearance_diameter(size)}
    return hole(size, shape=shape, engagement_percent=engagement_percent, hex_flat_percent=hex_flat_percent)


def hole_reach(h: dict) -> float:
    """A hole's radius as small_step measures it: a round hole's, a hex hole's corner."""
    if h.get("shape") == "hex":
        return float(h["flats"]) / math.sqrt(3)
    return float(h["diameter"]) / 2.0


def hub_hole_too_big(*, part: str, size: Size, hold: str, bore_mm: float, hub_od_mm: float,
                     round_bore: bool, hole_mm: float = 0.0, shape: str = "round",
                     engagement_percent: float = 0.0, hex_flat_percent: float = 0.0,
                     sizes=None) -> Optional[HoleTooBig]:
    """Why a hub's screw or insert hole can't be drilled, or None: the hole
    reaches DRILL_SHARE of the smaller of the bore's radius and the hub's (the
    bore's, on any hub wider than its bore). For /check and the page's
    warnings, on every app with hub screws. A round bore only (`round_bore`;
    a flat, key or hex bar has rules of its own); None without a hub.

    `part` names the part ("Pulley 1"); `size` a screw size or CUSTOM; the
    hole as hub_screw_hole cuts it. The Auto-fix (fix_size) is the largest
    smaller size of the same kind (metric or inch, out of `sizes`, the
    app's; all of them by default) whose hole fits, held the same way. None
    for an insert (another insert is a hardware choice) or a CUSTOM screw.

    `fixes` (0.58.0; Gear's and Sprocket's words, the owner, 2026-11-05):
    - a screw: (a) that smaller screw; for a captured nut, (b) a threaded
      hole for the same screw when its tap hole fits, and the warning then
      ends "use a smaller screw or a threaded hole.";
    - a heat-set insert of a named size: (a) a threaded hole, (b) a captured
      nut, each when its hole fits. The nut's pocket is the app's to check
      (its recheck, cct_common.autofix.fix_options).
    A larger Hub OD is never one: the limit is the bore's whenever there is
    a hub to warn about."""
    if not round_bore or bore_mm <= 0 or hub_od_mm <= bore_mm:
        return None
    h = hub_screw_hole(size, hold, hole_mm=hole_mm, shape=shape, engagement_percent=engagement_percent,
                       hex_flat_percent=hex_flat_percent)
    reach, limit = hole_reach(h), DRILL_SHARE * min(bore_mm, hub_od_mm) / 2.0
    if reach <= 0 or reach < limit:
        return None
    named = size != CUSTOM
    what = (f"the {size} heat-set insert" if named else "the heat-set insert") if hold == "insert" \
        else (f"the {size} set screw" if named else "the set screw")
    def fits(s, how):
        return hole_reach(hub_screw_hole(s, how, shape=shape, engagement_percent=engagement_percent,
                                         hex_flat_percent=hex_flat_percent)) < limit - WELD_TOL
    fix, fixes = None, []
    if named and hold != "insert":
        kind = METRIC_COARSE if get(size).name in METRIC_COARSE else UNC
        smaller = [s for s in (kind.values() if sizes is None else (get(n) for n in sizes if get(n).name in kind))
                   if s.major_diameter < get(size).major_diameter and fits(s, hold)]
        fix = max(smaller, key=lambda s: s.major_diameter).name if smaller else None
        if fix:
            fixes.append(HoleFix("size", fix))
        if hold == "nut" and fits(size, "thread"):
            fixes.append(HoleFix("hold", "thread"))
    elif named:
        fixes += [HoleFix("hold", how) for how in ("thread", "nut") if fits(size, how)]
    threaded = any(f == HoleFix("hold", "thread") for f in fixes)
    end = "use a smaller insert, or hold the screw by its thread or a captured nut" if hold == "insert" \
        else "use a smaller screw or a threaded hole" if threaded else "use a smaller screw"
    message = (f"{part + ': ' if part else ''}the Ø{2 * reach:.2f} mm hole for {what} is wider than 95 % of "
               f"the Ø{bore_mm:.2f} mm bore (it must stay under Ø{2 * limit:.2f} mm), so it can't be drilled "
               f"— {end}.")
    return HoleTooBig(message=message, hole_mm=2 * reach, limit_mm=2 * limit, fix_size=fix,
                      fixes=tuple(fixes[:3]))

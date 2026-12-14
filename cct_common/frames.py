"""frames.py — what a mount bolts to: T-slot extrusion profiles (0.97.0; the
owner, 2026-12-13, Q10 "as recommended", and "go with Mitsumi": Misumi
HFS5-2020 first; OpenBuilds V-slot and 80/20 only when asked).

    from cct_common import frames

    p = frames.get("misumi-hfs5-2020")
    p.slot_w, p.lip_t, p.slot_depth  # the slot: 6 wide, 2 lip, 6 face to bottom
    p.fix_offset                     # a fixing hole's line: 10 from a face's edge
    p.nuts                           # the nuts it takes, and their screws

Shared by MotorMountWebApp and PrintedBearingWebApp (its SPEC: "mounting to
a plate, 2020 extrusion or the goBILDA grid"). A profile is named by maker
and series, never as one "2020": the makers' 20 mm profiles differ in slot
width, depth and nut. Each figure is from the maker's own drawing, with its
basis, as in cct_common.motors; a figure the maker doesn't print is None.
MotorMount researches each profile into its docs/specs.md first; the rows
come here verbatim, so the move changes no number. Sources: docs/MOTORS.md
("Frames").

Fixing a part (MotorMount's specs.md §6): each face's fixing holes lie on
that face's slot centreline, anywhere along the length. On two parallel
rails the holes make a motors.HolePattern "rect" whose pitch across is the
rails' centre distance (the person's) and whose pitch along is the part's.

All sizes mm.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

MFR, SEC = "MFR", "SEC"


class FrameError(ValueError):
    def __init__(self, message: str, field: str = "frame"):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class TNut:
    """A nut the slot takes: "drop_in" (turned or pressed in from the face,
    after assembly) or "slide_in" (from the profile's end, before)."""
    name: str
    insert: str
    screws: Tuple[str, ...]         # the sizes the maker offers, ("M3", "M4", "M5")
    part: str = ""                  # the maker's part number
    length: Optional[float] = None  # along the slot
    width: Optional[float] = None   # across the slot, under the lips
    neck_w: Optional[float] = None  # the part that sits in the opening
    height: Optional[float] = None  # overall, the maker's "T" where it gives one
    body_h: Optional[float] = None  # the body below the rail's lips, as printed (0.98.1, MotorMount's
                                    # shortest screw: lip + body_h)
    source: str = ""
    basis: str = MFR
    note: str = ""


@dataclass(frozen=True)
class TSlotProfile:
    id: str
    maker: str
    series: str
    size: Tuple[float, float]       # outside, e.g. (20, 20)
    slot_w: Optional[float]         # the opening at the face
    slot_inner_w: Optional[float] = None    # the cavity under the lips
    lip_t: Optional[float] = None   # face to the lips' underside
    slot_depth: Optional[float] = None      # face to the slot bottom
    slots: int = 4                  # in all; one centred on each face for a 2020
    corner_r: Optional[float] = None
    core: Optional[float] = None    # the core's width
    core_bore: Optional[float] = None
    area: Optional[float] = None    # mm²
    i: Optional[Tuple[float, float]] = None  # Ix, Iy, mm⁴
    mass_kg_m: Optional[float] = None
    lengths: Optional[Tuple[float, float, float, float]] = None  # min, max, step, ±tol
    nuts: Tuple[TNut, ...] = ()
    source: str = ""
    basis: str = MFR
    note: str = ""

    @property
    def fix_offset(self) -> float:
        """A fixing hole's line from a face's edge: the slot's centreline."""
        return self.size[0] / 2


_HFS5 = ("Misumi EU catalogue p. 2-477, HFS5-2020 section and Details of slot; the US 2019 "
         "catalogue p. 2686 gives the same figures (MotorMountWebApp docs/specs.md §6, read 2026-12-13)")
_NUTS5 = "Misumi EU catalogue p. 2-561/562, 5 series nuts (MotorMountWebApp docs/specs.md §6, read 2026-12-13)"

PROFILES: list = [
    TSlotProfile(
        "misumi-hfs5-2020", "Misumi", "HFS5-2020", (20.0, 20.0),
        slot_w=6.0, slot_inner_w=12.0, lip_t=2.0, slot_depth=6.0, slots=4, corner_r=1.0,
        core=8.0, core_bore=4.2, area=183.0, i=(0.742e4, 0.742e4), mass_kg_m=0.50,
        lengths=(50.0, 4000.0, 0.5, 0.5),
        nuts=(
            TNut("Post-assembly stopper nut", "drop_in", ("M3", "M4", "M5"), part="HNTA5",
                 length=15.0, width=8.0, neck_w=5.8, height=3.2, body_h=2.5, source=_NUTS5,
                 note="2.5 below the neck; reference tightening torque M5 6.8 N·m"),
            TNut("Post-assembly insertion nut", "drop_in", ("M3", "M4"), part="HNTF5",
                 length=10.0, width=6.0, neck_w=5.8, height=4.1, body_h=3.3, source=_NUTS5,
                 note="rhombic, turns into the slot (6 across at 15°); body 3.3; T 4.1 steel, "
                      "5.0 sintered (HNTFSN5); M5 only in the HNTAT5 set"),
            TNut("Pre-assembly short nut", "slide_in", ("M3", "M4", "M5"), part="HNTJ5",
                 length=10.0, width=8.0, neck_w=5.8, height=4.1, body_h=3.3, source=_NUTS5,
                 note="slid in from an end before assembly; 3.3 / 4.1 as printed"),
        ),
        source=_HFS5,
        note="slot bottom a 120° V 0.3 deep on the centreline; Ø4.2 bore for end tapping; "
             "HFSB5 (black), CAF5 (clear) and HFSY5 (yellow) are the same section",
    ),
]
BY_ID = {p.id: p for p in PROFILES}


def get(profile_id: str) -> TSlotProfile:
    try:
        return BY_ID[profile_id]
    except (KeyError, TypeError):
        raise FrameError(f"No frame profile {profile_id!r}.") from None

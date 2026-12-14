"""motors.py — the one motor list for every rotary app (0.97.0; the owner,
2026-12-13, in CycloidalWebApp's tab: "the motor type options will go into
common code and be addressable by other rotational mechanisms. most notably
planetary. But also as a standalone option that can connect to other rotary
apps"; the build go "D16, start now", relayed by MotorMountWebApp).

    from cct_common import motors

    m = motors.get("neo")                     # MotorError naming the id
    m.torque_available(3000)                  # (N·m or None, why)
    m.face, m.output                          # the mounting face; the shaft (None = not sourced)
    motors.listed(mounted=True)               # only motors a mount can be built for
    motors.table()                            # JSON rows, for a page or an API

The torque rows are Gear, Belt & Chain Planner's train/motors.py, moved
here verbatim (ids, order, figures, sources, methods), so GBC's numbers do
not change: tests/test_motors.py pins every row. GBC's docs/specs/motors.md
gives each figure's source, page and date read (2026-10-21); the faces and
shafts added here are in docs/MOTORS.md (read 2026-12-13).

**DC motors** follow the linear model JVN, ReCalc and WPILib share:
ω(T) = ω_f·(1 − T/T_s), I(T) = I_f + (I_s − I_f)·T/T_s.

**Steppers** have no such line: holding torque is a standstill figure;
running torque is the pull-out curve, which belongs to the motor *and* its
driver and supply, so each curve keeps its test conditions. It is
interpolated linearly between its points and never extrapolated; the usable
speed is the highest speed reachable with the load times the safety factor
at or under the curve all the way (Oriental Motor G-6, Sf 1.5–2), so a
resonance dip limits every speed above it.

**Servos and BLDC motors** (the kinds are here; their rows come in v1.1,
the owner's Q7 "as recommended"): a servo's figures are the maker's per
voltage, stall and no-load, and a rated torque only where the maker gives
one; no DC line is drawn through a servo. A BLDC motor carries Kv, Kt, its
currents and only the torques its maker states.

**Geometry.** Every figure group carries its own basis: MFR (the maker's
drawing or page) or SEC (anyone else). A face or shaft that is None was not
sourced; a figure inside one that is None was not printed, and an app says
so rather than guessing. `mounted` (a mount can be built) needs an MFR face
whose hole positions are all known and an MFR output. SEC-only geometry is
offered marked "measure your part" (the owner's Q9 "as recommended").

All sizes mm, torques N·m, speeds rpm, currents A.
"""
from __future__ import annotations

import base64
import json
import math
import re
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Optional, Tuple

RPM = 2 * math.pi / 60
LBF = 4.44822161526        # N, JVN's constant
INCH = 0.0254              # m
IN = 25.4                  # mm

MFR, SEC = "MFR", "SEC"
KINDS = ("dc", "stepper", "servo", "bldc")

# Words a person can see: the owner's "texts ok" (Q5, 2026-12-13).
TEXTS = {
    "no_motor": "No motor {id!r} in the motor list.",
    "measure": "measure your part",
    "bad_port": "The motor face in the link can't be read: {why}.",
    "bad_custom": "The custom motor can't be used: {why}.",
    "custom_name": "Custom motor",
    "servo_rated": "rated torque",
    # The owner's "words ok" (2026-12-14): a BLDC or industrial servo is checked at its rated torque.
    "bldc_rated": "rated torque",
    "bldc_over_rated": "above the rated speed",
    "servo_half_stall": "half the stall torque (no rated torque printed)",
}


class MotorError(ValueError):
    """A motor or a face that can't be used; `field` names the input."""

    def __init__(self, message: str, field: str = "motor"):
        super().__init__(message)
        self.field = field


# ── Geometry ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class HolePattern:
    """One set of screw holes on a face.

    layout "square" (pitch = the square's side), "circle" (pitch = the bolt
    circle's diameter; holes at start_deg + i·step_deg, 0° on +x looking at
    the face), "rect" (pitch along × across), or None when the source gives
    no positions. hole "tapped" (screw is the thread), "through" (hole_d is
    the hole), or "unknown"."""
    screw: Optional[str] = None             # "M3", "#10-32"
    count: Optional[int] = None
    layout: Optional[str] = None
    pitch: Optional[float] = None
    across: Optional[float] = None          # rect only
    tol: Optional[float] = None             # ± on the pitch
    start_deg: Optional[float] = None
    step_deg: Optional[float] = None
    hole: str = "unknown"
    hole_d: Optional[float] = None          # through holes
    hole_d_tol: Optional[float] = None
    thread_depth: Optional[float] = None    # min engaged thread
    screw_in_max: Optional[float] = None    # the deepest a screw may go
    complete: bool = False                  # every hole's position is known
    note: str = ""

    def positions(self) -> Optional[list]:
        """The hole centres (x, y), or None when they aren't all known."""
        if not self.complete or self.pitch is None or not self.count:
            return None
        if self.layout == "square":
            h = self.pitch / 2
            return [(h, h), (-h, h), (-h, -h), (h, -h)][: self.count]
        if self.layout == "rect" and self.across is not None:
            a, b = self.pitch / 2, self.across / 2
            return [(a, b), (-a, b), (-a, -b), (a, -b)][: self.count]
        if self.layout == "circle" and self.start_deg is not None:
            step = self.step_deg if self.step_deg is not None else 360.0 / self.count
            r = self.pitch / 2
            return [(r * math.cos(math.radians(self.start_deg + i * step)),
                     r * math.sin(math.radians(self.start_deg + i * step))) for i in range(self.count)]
        return None


@dataclass(frozen=True)
class Ring:
    """A raised ring or boss on a face, other than the pilot."""
    d_in: float
    d_out: float
    h: float


@dataclass(frozen=True)
class Keepout:
    """An area a plate must clear: a circle (x, y, d) or a box (x, y, w, h)."""
    x: float
    y: float
    d: Optional[float] = None
    w: Optional[float] = None
    h: Optional[float] = None
    why: str = ""


@dataclass(frozen=True)
class CableExit:
    """Where the leads or connector leave: the side's angle (0° on +x, as
    HolePattern), and the box they need beyond the body."""
    angle_deg: Optional[float] = None
    box: Optional[Tuple[float, float, float]] = None
    note: str = ""


@dataclass(frozen=True)
class Face:
    """How a motor mounts. mount "face" (a front face with a pilot: NEMA,
    FRC), "ears" (RC servo tabs), "case_holes" (bus servos) or
    "stator_face" (an outrunner's fixed side: the body beyond it is the
    rotor and turns)."""
    patterns: Tuple[HolePattern, ...] = ()
    mount: str = "face"
    pilot_d: Optional[float] = None
    pilot_tol: Optional[Tuple[float, float]] = None     # (lower, upper) deviation
    pilot_h: Optional[float] = None
    body: Optional[str] = None             # "square" | "round" | "box"
    body_size: Optional[float] = None      # side or diameter (box: its L)
    body_box: Optional[Tuple[float, float, float]] = None   # L × W × H, "box" only
    body_len: Optional[float] = None
    corner: Optional[float] = None         # a square body's chamfer
    raised: Tuple[Ring, ...] = ()
    keepouts: Tuple[Keepout, ...] = ()
    cable: Optional[CableExit] = None
    tab_height: Optional[float] = None     # "ears": base to the tabs' underside
    source: str = ""
    basis: str = MFR
    note: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.patterns) and all(p.complete for p in self.patterns)


@dataclass(frozen=True)
class Spline:
    """A spline's teeth: an involute spline by module and pressure angle
    (cct_common.splines.involute), as the maker prints it."""
    teeth: int
    module: Optional[float] = None
    pressure_deg: Optional[float] = None
    standard: str = ""                     # the maker's name: "SplineXS", "Futaba 25T"


@dataclass(frozen=True)
class Shaft:
    """An output shaft. form "round" | "dflat" | "keyed" | "spline" |
    "hex_bore" (the motor takes a shaft: Vortex)."""
    form: str
    d: Optional[float] = None
    d_tol: Optional[Tuple[float, float]] = None
    out: Optional[Tuple[float, float]] = None     # (min, max) from the face
    flat: Optional[float] = None                  # across the D's flat
    flat_tol: Optional[float] = None
    flat_len: Optional[Tuple[float, float]] = None
    flat_from_end: Optional[float] = None
    key_w: Optional[float] = None
    key_h: Optional[float] = None
    key_len: Optional[float] = None
    key_from_end: Optional[float] = None
    spline: Optional[Spline] = None
    hex_af: Optional[float] = None                # hex_bore: across flats
    end_thread: Optional[str] = None              # a tapped hole in the shaft's end
    adapters: Tuple[str, ...] = ()                # the maker's adapters, as named
    radial_n: Optional[float] = None
    radial_at: Optional[float] = None             # mm from the face
    axial_n: Optional[float] = None
    rear: Optional["Shaft"] = None
    fitted: Optional["Shaft"] = None              # hex_bore: the maker's shaft a mount is built for
    source: str = ""
    basis: str = MFR
    note: str = ""

    @property
    def needs_adapter(self) -> bool:
        """Q3, the owner's "motors rest rec" (2026-12-13): a spline or hex-bore
        output takes a bought adapter, named in the app's BOM. A printed spline
        bore only where the maker publishes the tooth form (bore() refuses
        otherwise)."""
        return self.form in ("spline", "hex_bore")

    @property
    def adapter(self) -> Optional[str]:
        """The adapter a BOM names: the maker's first listed, or None when the
        maker lists none (the person names their own)."""
        return self.adapters[0] if self.needs_adapter and self.adapters else None

    def bore(self) -> dict:
        """The hub side, in the apps' Bore Shape fields (Planetary's and
        Cycloidal's geometry/bore.py; Pulley's and Sprocket's): bore,
        bore_shape, and bore_flat (the flat's depth) / key_w where they apply.
        A keyway's depth is the app's, from cct_common.keys; a spline needs its
        published tooth form; a hex bore takes one of the maker's shafts."""
        if self.form == "hex_bore":
            if self.fitted is not None:           # the owner's motors 1 (2026-12-13): the first REV shaft
                return self.fitted.bore()
            raise MotorError("This motor takes one of its maker's shafts, not a bore.", "bore")
        if self.d is None:
            raise MotorError("This motor's shaft diameter isn't known.", "bore")
        out = {"bore": self.d, "bore_shape": "round"}
        if self.form == "dflat" and self.flat is not None:
            out.update(bore_shape="dflat", bore_flat=round(self.d - self.flat, 4))
        elif self.form == "keyed" and self.key_w is not None:
            out.update(bore_shape="keyway", key_w=self.key_w)
        elif self.form == "spline":
            sp = self.spline
            if sp is None or sp.module is None or sp.pressure_deg is None:
                raise MotorError("This motor's spline tooth form isn't published.", "bore")
            out.update(bore_shape="spline", spline={"teeth": sp.teeth, "module": sp.module,
                                                    "pressure_deg": sp.pressure_deg})
        return out


@dataclass(frozen=True)
class SplineHorn:
    """A servo's splined output and its horn."""
    spline: Spline
    od: Optional[float] = None
    horn_screw: Optional[str] = None
    horn_patterns: Tuple[HolePattern, ...] = ()
    horn_d: Optional[float] = None
    rear: Optional[Shaft] = None          # a double-shaft servo's idler side
    source: str = ""
    basis: str = MFR
    note: str = ""


@dataclass(frozen=True)
class RotorFace:
    """An outrunner's output: no shaft; the load bolts to the rotor. Each
    pattern may have alternates (a maker that prints two hole circles, one
    per unit)."""
    patterns: Tuple[HolePattern, ...] = ()
    alternates: Tuple[HolePattern, ...] = ()
    stub: Optional[Shaft] = None
    bore: Optional[float] = None          # a hollow (gimbal) motor's bore
    od: Optional[float] = None
    source: str = ""
    basis: str = MFR
    note: str = ""


# ── Motors ──────────────────────────────────────────────────────────────────

class _Motor:
    kind = ""

    @property
    def mounted(self) -> bool:
        """Listed where a mount is built: a complete MFR face and an MFR
        output whose size is known."""
        f, o = self.face, self.output
        return self.buildable and f.basis == MFR and o.basis == MFR

    @property
    def buildable(self) -> bool:
        """A mount can be drawn from these figures, whoever gave them (a
        Custom motor's are the person's)."""
        f, o = self.face, self.output
        if f is None or o is None or not f.complete:
            return False
        if isinstance(o, Shaft):
            return o.d is not None or (o.fitted is not None and o.fitted.d is not None)
        if isinstance(o, SplineHorn):
            return o.od is not None
        return bool(o.patterns)

    def shaft_clear(self) -> Optional[float]:
        """The shortest length of shaft beyond the pilot (out − pilot height),
        or None when either isn't printed."""
        o, f = self.output, self.face
        if not isinstance(o, Shaft) or o.out is None or f is None or f.pilot_h is None:
            return None
        return o.out[0] - f.pilot_h


@dataclass(frozen=True)
class DCMotor(_Motor):
    id: str
    name: str
    volts: float
    free_rpm: float
    stall_nm: float
    stall_a: float
    free_a: float
    shaft: Optional[str]                    # the source's words
    source: str
    basis: str = MFR
    family: str = "FRC"
    face: Optional[Face] = None
    output: Optional[Shaft] = None
    mass_g: Optional[float] = None
    warning: str = ""                      # the owner's words, shown on the Motor card (0.98.1)
    datasheet: str = ""                    # the maker's own page, https (0.98.2, D-38): the card's link
    kind = "dc"

    def speed_at(self, torque_nm: float) -> float:
        """rpm on the line at this torque (0 at stall and beyond)."""
        return max(0.0, self.free_rpm * (1 - torque_nm / self.stall_nm))

    def torque_at(self, rpm: float) -> float:
        return max(0.0, self.stall_nm * (1 - rpm / self.free_rpm))

    def current_at(self, torque_nm: float) -> float:
        return self.free_a + (self.stall_a - self.free_a) * torque_nm / self.stall_nm

    @property
    def peak_power_w(self) -> float:
        return self.free_rpm * RPM * self.stall_nm / 4

    def torque_available(self, rpm: float):
        if rpm < 0 or rpm > self.free_rpm:
            return None, f"outside 0 to {self.free_rpm:g} rpm (free speed)"
        return self.torque_at(rpm), "the speed–torque line"


@dataclass(frozen=True)
class Stepper(_Motor):
    id: str
    name: str
    holding_nm: float
    rated_a: float
    shaft: str
    curve: Tuple[Tuple[float, float], ...]   # (rpm, pull-out N·m), ascending; () = none published
    conditions: str
    source: str
    basis: str = MFR
    family: str = "Stepper"
    face: Optional[Face] = None
    output: Optional[Shaft] = None
    mass_g: Optional[float] = None
    encoder: bool = False
    warning: str = ""                      # the owner's words, shown on the Motor card (0.98.1)
    datasheet: str = ""                    # the maker's own page, https (0.98.2, D-38): the card's link
    kind = "stepper"

    def pullout_at(self, rpm: float) -> Optional[float]:
        """Pull-out torque at this speed, or None outside the published curve."""
        c = self.curve
        if not c or rpm < c[0][0] or rpm > c[-1][0]:
            return None
        for (r0, t0), (r1, t1) in zip(c, c[1:]):
            if r0 <= rpm <= r1:
                return t0 + (t1 - t0) * (rpm - r0) / (r1 - r0)
        return c[-1][1]

    def usable_speed(self, load_nm: float, safety: float = 2.0):
        """(rpm, why): the highest speed reachable from the curve's start with
        load × safety ≤ pull-out all the way; None when even its first point fails."""
        need = load_nm * safety
        c = self.curve
        if not c:
            return None, "no pull-out curve published"
        if c[0][1] < need:
            return None, f"needs {need:.3g} N·m; the curve starts at {c[0][1]:.3g} N·m"
        for (r0, t0), (r1, t1) in zip(c, c[1:]):
            if t1 < need:
                return r0 + (r1 - r0) * (t0 - need) / (t0 - t1), "the pull-out curve"
        return c[-1][0], "the end of the published curve"

    def torque_available(self, rpm: float):
        t = self.pullout_at(rpm)
        if t is None:
            return None, ("no pull-out curve published" if not self.curve
                          else "outside the published pull-out curve")
        return t, "the pull-out curve (" + self.conditions + ")"


@dataclass(frozen=True)
class Rating:
    """One of a servo maker's printed operating points."""
    volts: float
    stall_nm: float
    free_rpm: Optional[float] = None
    rated_nm: Optional[float] = None
    printed: str = ""                       # the figure in the maker's units


@dataclass(frozen=True)
class Servo(_Motor):
    """An RC (PWM) or smart bus servo. Torque is the maker's stall figure;
    rated only where the maker prints one."""
    id: str
    name: str
    ratings: Tuple[Rating, ...]
    rotation: str                          # "180°", "300°", "continuous", ...
    source: str
    basis: str = MFR
    family: str = "Servo"
    face: Optional[Face] = None
    output: Optional[object] = None        # SplineHorn
    mass_g: Optional[float] = None
    variant_of: Optional[str] = None       # one housing, several gear codes
    warning: str = ""                      # the owner's words, shown on the Motor card (0.98.1)
    datasheet: str = ""                    # the maker's own page, https (0.98.2, D-38): the card's link
    kind = "servo"

    def torque_available(self, rpm: float):
        return None, "a servo's torque is a stall figure, not a curve"

    def check_nm(self, rating: Rating):
        """Q8, the owner's "motors rest rec" (2026-12-13): the torque a load is
        checked against at one of this servo's ratings: the maker's rated
        torque where printed, else half the stall torque; with the words the
        app shows beside it, so the person sees which."""
        if rating.rated_nm is not None:
            return rating.rated_nm, TEXTS["servo_rated"]
        return rating.stall_nm / 2, TEXTS["servo_half_stall"]


@dataclass(frozen=True)
class BLDC(_Motor):
    """A brushless motor used as an actuator: only the torques its maker
    states, never Kt × I products. A maker that rates its motor (StepperOnline:
    volts, rated current, power, speed and torque) is checked at the rated
    torque up to the rated speed (the owner, 2026-12-14); an outrunner with
    only a peak torque at its peak. family "Servo" for an industrial servo
    (a brushless motor with an encoder, its maker's rated figures)."""
    id: str
    name: str
    kv: Optional[float]
    kt: Optional[float]
    cont_a: Optional[float]
    peak_a: Optional[float]
    peak_nm: Optional[float]
    max_rpm: Optional[float]
    source: str
    basis: str = MFR
    family: str = "BLDC"
    face: Optional[Face] = None
    output: Optional[object] = None        # Shaft or RotorFace
    mass_g: Optional[float] = None
    volts: Optional[float] = None
    rated_nm: Optional[float] = None
    rated_rpm: Optional[float] = None
    rated_w: Optional[float] = None
    supply: str = ""                       # the driver's input, as printed ("220VAC", "20-50VDC")
    shaft: str = ""                        # where the shaft's form isn't printed: its size only
    note: str = ""
    warning: str = ""                      # the owner's words, shown on the Motor card (0.98.1)
    datasheet: str = ""                    # the maker's own page, https (0.98.2, D-38): the card's link
    kind = "bldc"

    def torque_available(self, rpm: float):
        if self.rated_nm is not None:
            if self.rated_rpm is not None and rpm > self.rated_rpm:
                return None, TEXTS["bldc_over_rated"]
            return self.rated_nm, TEXTS["bldc_rated"]
        if self.peak_nm is None:
            return None, "the maker states no torque"
        return self.peak_nm, "the maker's peak torque"


# ── The list ────────────────────────────────────────────────────────────────
# Faces and shafts: docs/MOTORS.md (read 2026-12-13).

_A0842 = "StepperOnline 17HS19-2004S1 drawing A0842 rev 0 (2025-08-01), p. 1"
_A1152 = "StepperOnline 23HS22-2804S drawing A1152 (2025-08-01), p. 1"
_A0648 = "StepperOnline 17HS15-1504S1 drawing A0648 rev 0 (2025-07-30), p. 1"
_MK1301 = "MotionKing HB Stepper Motor Catalog MK1301 Rev.05, p. 9 (17H2A series dimensions)"
_WCP_X60 = ("WCP docs, Kraken X60 Physical Specifications, Mounting Kraken X60 and SplineXS "
            "Shaft pages, docs.wcproducts.com (read 2026-12-13)")
_FAL = "CTRE Falcon 500 v3 User's Guide, Rev. 2/15/23, pp. 17 and 20"
_REV_NEO = "REV NEO datasheet REV-21-1650-DS-01, p. 1; revrobotics.com/rev-21-1650 (read 2026-12-13)"
_REV_550 = "REV NEO 550 datasheet REV-21-1651-DS-01, p. 1; revrobotics.com/rev-21-1651 (read 2026-12-13)"
_REV_VTX = ("REV docs, NEO Vortex Mechanical Specifications; revrobotics.com/rev-21-1652 and "
            "rev-21-2807 (read 2026-12-13)")
_WCP_X60_FIG = ("WCP docs figures \"Kraken X60 - Mounting Holes.svg\" and \"... (Detailed).svg\" "
                "(read 2026-12-13): the hole places as drawn")
_REV_NEO_DR = "REV drawing REV-21-1650 NEO Brushless Motor V1.1 (11/9/2022)"
_REV_550_DR = "REV drawing REV-41-1651 NEO 550 Brushless Motor (5/18/2021)"
_REV_VTX_DR = "REV drawing REV-21-1652 and REV-11-2159 NEO Vortex and SPARK Flex (3/3/2026)"
# Positions read off a drawing where no angle is printed count as the maker's
# (the owner's motors 4, 2026-12-13); each such pattern says so in its note.

FACE_17HS19 = Face(
    patterns=(HolePattern("M3", 4, "square", 31.0, tol=0.2, hole="tapped", thread_depth=4.5,
                          complete=True),),
    pilot_d=22.0, pilot_tol=(-0.05, 0.0), pilot_h=2.0,
    body="square", body_size=42.3, body_len=48.0, source=_A0842,
    note="body 42.3 and 48 are the drawing's maxima")
SHAFT_17HS19 = Shaft("dflat", d=5.0, d_tol=(-0.012, 0.0), out=(23.0, 25.0), flat=4.5, flat_tol=0.1,
                     flat_len=(14.75, 15.25), radial_n=21.0, radial_at=20.0, source=_A0842)
FACE_17HS15 = Face(
    patterns=(HolePattern("M3", 4, "square", 31.0, tol=0.2, hole="tapped", thread_depth=4.5,
                          complete=True),),
    pilot_d=22.0, pilot_tol=(-0.05, 0.0), pilot_h=2.0,
    body="square", body_size=42.3, body_len=40.0, source=_A0648,
    note="body 42.3 is the drawing's maximum; length 39±1")
SHAFT_17HS15 = Shaft("dflat", d=5.0, d_tol=(-0.012, 0.0), out=(23.0, 25.0), flat=4.5, flat_tol=0.1,
                     flat_len=(14.75, 15.25), radial_n=21.0, radial_at=20.0, axial_n=10.0,
                     source=_A0648)
FACE_17HS4401 = Face(
    patterns=(HolePattern("M3", 4, "square", 31.0, tol=0.1, hole="tapped", thread_depth=4.5,
                          complete=True),),
    pilot_d=22.0, pilot_tol=(-0.033, 0.0), pilot_h=2.0,
    body="square", body_size=42.3, body_len=40.0, source=_MK1301,
    note="body 42.3 and 40 (17HS4XXX) are the catalogue's maxima")
SHAFT_17HS4401 = Shaft("round", d=5.0, d_tol=(-0.012, 0.0), out=(23.5, 24.5), source=_MK1301,
                       note="round: the catalogue drawing shows no flat")
FACE_23HS22 = Face(
    patterns=(HolePattern(None, 4, "square", 47.14, tol=0.2, hole="through", hole_d=5.2,
                          hole_d_tol=0.25, complete=True),),
    pilot_d=38.1, pilot_tol=(-0.05, 0.0), pilot_h=1.6,
    body="square", body_size=57.3, body_len=56.0, source=_A1152,
    note="body 57.3 and 56 are the drawing's maxima")
SHAFT_23HS22 = Shaft("dflat", d=6.35, d_tol=(-0.012, 0.0), out=(20.0, 22.0), flat=5.85, flat_tol=0.15,
                     flat_len=(14.75, 15.25), source=_A1152)
FACE_KRAKEN_X60 = Face(
    patterns=(HolePattern("#10-32", 11, "circle", 2 * IN, start_deg=-60.0, step_deg=30.0, hole="tapped",
                          screw_in_max=0.25 * IN, complete=True,
                          note="11 holes at 30° steps on the 2\" circle; blind, 0.250\" deep. The empty "
                               "place is at 270°, at the flat opposite the bump (0° on +x, the bump at "
                               "90°): drawn in WCP's figures, no angle printed"),),
    pilot_d=0.75 * IN, pilot_h=0.1875 * IN,
    body="round", body_size=60.0, body_len=75.0, source=_WCP_X60 + "; " + _WCP_X60_FIG,
    note="63.5 mm over the bump; 75 mm with the Talon FX (WCP-0940)")
SHAFT_KRAKEN_X60 = Shaft("spline", d=8.0, spline=Spline(15, 0.5, 30.0, "SplineXS"),
                         end_thread="#10-32", adapters=("WCP-1118 SplineXS to 1/2\" rounded hex",),
                         source=_WCP_X60,
                         note="\"8mm OD x 1.250\" L\"; non-replaceable; the length's datum is not printed")
FACE_FALCON = Face(
    patterns=(HolePattern("#10-32", 6, "circle", 2 * IN, hole="tapped",
                          note="6x #10-32 on a 2\" bolt circle, blind; their angles are not printed"),),
    body="round", body_size=60.0, body_len=89.9, source=_FAL,
    note="pilot not printed in the User's Guide")
SHAFT_FALCON = Shaft("spline", spline=Spline(14, 0.5, None, "Falcon spline"), end_thread="#8-32",
                     source=_FAL, note="\"14 Tooth, 0.5 Module Spline Shaft\"; OD, length and pressure angle "
                                       "not printed")
FACE_NEO = Face(
    patterns=(HolePattern("#10-32", 7, "circle", 2 * IN, start_deg=0.0, step_deg=45.0, hole="tapped",
                          screw_in_max=5.5, complete=True,
                          note="\"7 x 10-32 UNF\" 0.22in [5.5mm] deep on the 2.00in circle; drawn at 45° "
                               "steps with the 315° place (by the wires) empty, no angle printed. The "
                               "product page's \"0.5in\" is the shaft end's hole (the owner's motors 5)"),),
    pilot_d=19.05, pilot_h=3.5, body="round", body_size=60.0, body_len=58.25,
    source=_REV_NEO + "; " + _REV_NEO_DR, note="the drawing's body length is 58.3")
SHAFT_NEO = Shaft("keyed", d=8.0, out=(35.0, 35.0), key_w=2.0, end_thread="#10-32", source=_REV_NEO,
                  note="key length and position not printed; the #10-32 end hole is v1.1's")
FACE_NEO_550 = Face(
    patterns=(HolePattern("M3", 4, "circle", 25.0, start_deg=0.0, step_deg=90.0, hole="tapped",
                          thread_depth=4.75, screw_in_max=5.0, complete=True,
                          note="\"M3 X 0.5MM\" 4.75MM deep, TYP., on the 25.0 circle, on the drawing's "
                               "centre lines (90° apart, the owner's motors 3); \"max screw engagement "
                               "0.20in (5mm)\""),),
    pilot_d=13.0, body="round", body_size=35.0, body_len=44.5, source=_REV_550 + "; " + _REV_550_DR,
    note="pilot height not printed; the rear face has M3 x 4.75 on a 16.0 circle")
SHAFT_NEO_550 = Shaft("round", d=3.175, out=(7.0, 7.0), source=_REV_550)
FACE_VORTEX = Face(
    patterns=(HolePattern("#10-32", 3, "circle", 2 * IN, start_deg=-45.0, step_deg=45.0, hole="tapped",
                          screw_in_max=6.3, complete=True,
                          note="\"6 x\" 10-32 UNF \"0.25in [6.3mm] max.\" on the 2.00in circle, \"45.0deg\": "
                               "the three on the connector's side (-45°, 0°, 45°)"),
              HolePattern("#10-32", 3, "circle", 2 * IN, start_deg=135.0, step_deg=45.0, hole="tapped",
                          screw_in_max=6.3, complete=True,
                          note="the three opposite (135°, 180°, 225°); 90° and 270° hold the SPARK "
                               "Flex's 4 x M3 screws"),),
    body="round", body_size=60.0, body_len=79.7, source=_REV_VTX + "; " + _REV_VTX_DR,
    note="79.7 mm docked (SPARK Flex or Solo Adapter); footprint 2 in across the narrow side; "
         "pilot not printed")
SHAFT_VORTEX = Shaft("hex_bore", hex_af=0.5 * IN, end_thread="#10-32",
                     adapters=("REV-21-2807 Vortex Shaft - 8 mm (keyed 2 mm, 24 mm, 35.4 mm exposed)",
                               "REV-21-2827 Vortex Shaft - Falcon Compatible Spline",
                               "REV-21-2849 Vortex Shaft - 15T Spline",
                               "REV-21-2848 Vortex Shaft - MAXSwerve Integrated Key",
                               "REV-21-6800 Vortex Shaft - 20 DP Gear - 7T",
                               "REV-21-2130 Vortex MAXPlanetary Input Kit"),
                     fitted=Shaft("keyed", d=8.0, out=(35.4, 35.4), key_w=2.0, key_len=24.0, source=_REV_VTX,
                                  note="REV-21-2807, the first listed: a mount is built for it (the owner's "
                                       "motors 1, 2026-12-13)"),
                     source=_REV_VTX, note="rotor bore \"1/2 in hex with 7.5° half-angle taper\"; "
                                           "the motor takes one of REV's shafts")

# docs/specs/motors.md §1a (FRC, 12 V), §3 (small DC) of Gear, Belt & Chain Planner.
_CTRE = "CTRE Motor Testing Lab, motors.ctr-electronics.com (read 2026-10-21)"
_VEX = "VEX motors.vex.com experimental data, Wayback snapshot (read 2026-10-21)"
_X60 = dict(face=FACE_KRAKEN_X60, output=SHAFT_KRAKEN_X60)
_FALCON = dict(face=FACE_FALCON, output=SHAFT_FALCON, mass_g=560.0)
DC_MOTORS = [
    DCMotor("kraken-x60", "Kraken X60", 12, 6065, 7.157, 374.4, 2.83, "SplineXS 8 mm", _CTRE, **_X60),
    DCMotor("kraken-x60-foc", "Kraken X60 (FOC)", 12, 5785, 9.362, 476.1, 3.50, "SplineXS 8 mm", _CTRE, **_X60),
    DCMotor("kraken-x44", "Kraken X44", 12, 7758, 4.113, 279.1, 3.16, "SplineXS 8 mm", _CTRE),
    DCMotor("kraken-x44-foc", "Kraken X44 (FOC)", 12, 7368, 5.011, 329.2, 3.23, "SplineXS 8 mm", _CTRE),
    DCMotor("falcon-500", "Falcon 500", 12, 6380, 4.69, 257, 1.5, "14T 0.5-module spline",
            "CTRE Falcon 500 v3 User's Guide, p. 17", **_FALCON),
    DCMotor("falcon-500-foc", "Falcon 500 (FOC)", 12, 6079, 5.84, 304, 1.5, "14T 0.5-module spline",
            "CTRE Falcon 500 v3 User's Guide, p. 17", **_FALCON),
    DCMotor("neo", "NEO", 12, 5676, 2.6, 105, 1.8, "8 mm keyed",
            "REV NEO datasheet REV-21-1650-DS-01, p. 1 (measured through a SPARK MAX)",
            face=FACE_NEO, output=SHAFT_NEO, mass_g=425.0),
    DCMotor("neo-vortex", "NEO Vortex", 12, 6784, 3.6, 211, 3.6, "1/2\" hex bore (shafts vary)",
            "REV NEO Vortex page rev-21-1652 (REV's dynamometer)",
            face=FACE_VORTEX, output=SHAFT_VORTEX, mass_g=447.0),
    DCMotor("neo-550", "NEO 550", 12, 11000, 0.97, 100, 1.4, "3.175 mm",
            "REV NEO 550 datasheet REV-21-1651-DS-01, p. 1",
            face=FACE_NEO_550, output=SHAFT_NEO_550, mass_g=142.0),
    DCMotor("cim", "CIM", 12, 5330, 2.41, 131, 2.7, "8 mm, 2 mm key", _VEX),
    DCMotor("mini-cim", "Mini CIM", 12, 5840, 1.41, 89, 3, "8 mm, 2 mm key", _VEX),
    DCMotor("bag", "BAG", 12, 13180, 0.43, 53, 1.8, "4 mm", _VEX),
    DCMotor("775pro", "775pro", 12, 18730, 0.71, 134, 0.7, "5 mm", _VEX),
    DCMotor("minion", "CTRE Minion", 12, 7704, 3.173, 211.6, 2.21, None, _CTRE),
    DCMotor("redline-775", "AndyMark 775 RedLine (am-3775a)", 12, 21020, 0.7, 130.12, 3.81, "5 mm",
            "AndyMark am-3775a performance curve (Chiaphua test 2018-05-10), p. 1; stall extrapolated",
            family="Brushed"),
    DCMotor("rs-775wc-8514", "Mabuchi RS-775WC-8514", 18, 19500, 1.216, 130, 2.7, None,
            "Mabuchi product page id=129", family="Brushed"),
    DCMotor("pololu-1101", "Pololu micro metal gearmotor 100:1 HP 6V", 6, 310, 0.1667, 1.6, 0.1, "3 mm D",
            "Pololu #1101; micro metal gearmotors datasheet rev 6.2, p. 4 (stall theoretical)",
            family="Gear motor"),
    DCMotor("pololu-1093", "Pololu micro metal gearmotor 30:1 HP 6V", 6, 1000, 0.0559, 1.6, 0.1, "3 mm D",
            "Pololu #1093; micro metal gearmotors datasheet rev 6.2, p. 4 (stall theoretical)",
            family="Gear motor"),
]

# The makers' own pages for the card's Datasheet link (0.98.2, the owner's D-38 "q4 a"), each opened
# plainly 2026-12-14. VEX's motors.vex.com, where the CIM, Mini CIM, BAG and 775pro figures came from,
# now goes to VEX's home page, so those four have none; CTRE's motors (Kraken X44, Minion, Falcon) name
# only its test lab or a guide, so none either.
_WCP_X60 = "https://docs.wcproducts.com/welcome/electronics/kraken-x60/kraken-x60-motor/overview-and-features/physical-specifications"
_DC_PAGES = {
    "kraken-x60": _WCP_X60, "kraken-x60-foc": _WCP_X60,
    "neo": "https://www.revrobotics.com/rev-21-1650/",
    "neo-550": "https://www.revrobotics.com/rev-21-1651/",
    "neo-vortex": "https://www.revrobotics.com/rev-21-1652/",
}
DC_MOTORS = [replace(m, datasheet=_DC_PAGES.get(m.id, "")) for m in DC_MOTORS]
STEPPERS = [
    Stepper("17hs19-2004s1", "NEMA 17 StepperOnline 17HS19-2004S1", 0.59, 2.0, "5 mm D-cut",
            ((100, 0.413), (300, 0.407), (400, 0.423), (600, 0.363), (800, 0.287), (1000, 0.232),
             (1200, 0.172)),
            "DM320T driver, 24 V, 1600 microstep, 2.2 A peak",
            "StepperOnline 17HS19-2004S1 datasheet and torque curve (read off the plot, ±0.003 N·m)",
            face=FACE_17HS19, output=SHAFT_17HS19),
    Stepper("17hs15-1504s1", "NEMA 17 StepperOnline 17HS15-1504S1", 0.45, 1.5, "5 mm D-cut",
            ((30, 0.42), (210, 0.43), (300, 0.40), (510, 0.30), (600, 0.25), (810, 0.18), (1200, 0.10)),
            "DM542T driver, 24 V, 1.69 A, 2000 microstep",
            "StepperOnline 17HS15-1504S1 datasheet and torque curve (vector PDF)",
            face=FACE_17HS15, output=SHAFT_17HS15, mass_g=280.0),
    Stepper("17hs4401", "NEMA 17 MotionKing 17HS4401", 0.40, 1.7, "5 mm", (),
            "no pull-out curve published", "MotionKing catalogue MK1301 Rev.05, p. 9",
            face=FACE_17HS4401, output=SHAFT_17HS4401, mass_g=280.0),
    Stepper("23hs22-2804s", "NEMA 23 StepperOnline 23HS22-2804S", 1.24, 2.8, "6.35 mm D-cut",
            ((50, 1.300), (100, 1.200), (150, 1.190), (200, 1.190), (250, 1.090), (300, 1.092), (350, 0.992),
             (400, 0.795), (450, 0.793), (500, 0.697), (550, 0.696), (600, 0.521), (650, 0.521), (700, 0.520),
             (750, 0.521), (800, 0.439)),
            "DM556T driver, 24 V, 2.8 A peak, 2000 microstep",
            "StepperOnline 23HS22-2804S product page, Torque Curves data table (read 2026-12-14; it replaced the 2025 PDF curve: 24 V, 2.8 A, 1600 microstep, driver not named, a dip at 525 rpm)",
            face=FACE_23HS22, output=SHAFT_23HS22),
]
SERVOS: list = []      # v1.1 (Q7)
# StepperOnline's plain BLDC motors, 12-48 V, not discontinued (the owner, 2026-12-14), each
# row verbatim from its product page's Specifications: model, volts, rated A, W, rpm, N·m, body
# length, frame (N17/N23/N34 NEMA; S42 42 x 42; R42/R57 round), shaft (O round, D D-cut, K keyed),
# shaft Ø and length. Peak torque, Kt and the hole pattern are not on the pages.
_SO_BLDC_ROWS = """\
42BLR43-24-01,24,0.91,13,2000,0.062,43,R42,O,5,20
42BLS40-24-01,24,1.8,26,4000,0.063,39.2,S42,O,5,20
42BLS60-24-01,24,3.4,52.5,4000,0.125,59.2,S42,O,5,20
42BSA46-24-01,24,1.80,25,3000,0.08,46,N17,O,5,24
42BSA62-24-01,24,3.30,50,3000,0.16,62,N17,O,5,24
42BSA62-36-01,36,2.2,50,3000,0.16,62,N17,O,5,24
42BSA78-24-01,24,4.80,75,3000,0.24,78,N17,O,5,24
42BSA78-48-01,48,2.40,75,3000,0.24,78,N17,O,5,24
42BSB101-24-01,24,4.7,79,3000,0.25,101,N17,O,5,20
42BSB101-48-01,48,2.3,79,3000,0.25,101,N17,O,5,20
42BSB41-24-01,24,1.2,20,3000,0.063,41,N17,O,5,20
42BSB61-24-01,24,2.3,39,3000,0.125,61,N17,O,5,20
42BSB61-48-01,48,1.2,39,3000,0.125,61,N17,O,5,20
42BSB81-24-01,24,3.6,60,3000,0.19,81,N17,O,5,20
42BSB81-48-01,48,1.8,60,3000,0.19,81,N17,O,5,20
42BYA43-24-01,24,1.00,13,3000,0.04,43,R42,O,5,20
42BYA51-24-01,24,1.80,25,3000,0.08,51,R42,O,5,20
42BYA73-24-01,24,3.30,50,3000,0.16,73,R42,O,5,20
57BYA54-12-01,12,5.9,50,3000,0.16,53.5,R57,D,8,21
57BYA54-24-01,24,2.9,50,3000,0.16,53.5,R57,D,8,21
57BYA74-24-01,24,5.7,101,3000,0.32,73.5,R57,D,8,21
57BYA74-36-01,36,3.8,101,3000,0.32,73.5,R57,D,8,21
57BYA94-36-01,36,5.4,141,3000,0.45,93.5,R57,D,8,21
57BYA94-48-01,48,4.0,141,3000,0.45,93.5,R57,D,8,21
57BYA114-48-01,48,5.4,188,3000,0.6,113.5,R57,D,8,21
57BYB114-48-01,48,5.1,179,3000,0.57,113.5,N23,D,8,21
57BYB54-12-01,12,6.7,50,3000,0.16,53.5,N23,D,8,21
57BYB54-24-01,24,3.1,50,3000,0.16,53.5,N23,D,8,21
57BYB74-24-01,24,5.2,91,3000,0.29,73.5,N23,D,8,21
57BYB74-36-01,36,3.5,91,3000,0.29,73.5,N23,D,8,21
57BYB94-36-01,36,4.9,129,3000,0.41,93.5,N23,D,8,21
57BYB94-48-01,48,3.7,129,3000,0.41,93.5,N23,D,8,21
57BLR50-36-01,36,2,46,4000,0.11,49.1,N23,D,8,25
57BLR70-24-02,24,10.4,172,3500,0.47,74,N23,O,8,25
57BLR70-36-01,36,4.2,99,4300,0.22,69.1,N23,O,8,25
57BLR110-36-01,36,7.3,184,4000,0.44,113.1,N23,O,8,25
57BLY54-24-01,24,4.1,67,4000,0.16,,R57,O,8,21
57BSA100-36-01,36,7.2,188,3000,0.6,100,N23,D,8,21
57BSA100-48-01,48,5.4,188,3000,0.6,100,N23,D,8,21
57BSA58-24-01,24,3.6,63,3000,0.2,58,N23,D,8,21
57BSA79-36-01,36,4.8,126,3000,0.4,79,N23,D,8,21
57BSD116-36-01,36,7.2,188,3000,0.6,116,N23,D,8,21
57BSD116-48-01,48,5.4,188,3000,0.6,116,N23,D,8,21
57BSD76-24-01,24,5.4,94,3000,0.3,76,N23,D,8,21
57BSD76-36-01,36,3.6,94,3000,0.3,76,N23,D,8,21
57BSD96-36-01,36,5.4,141,3000,0.45,96,N23,D,8,21
86BSA70-24-01,24,6.2,110,3000,0.35,69.6,N34,K,14,35
86BSA108-48-01,48,11.7,440,3000,1.4,107.6,N34,K,14,35
86BSA135-48-01,48,17.1,660,3000,2.1,134.6,N34,K,14,35
"""
_FRAMES = {"N17": ("square", 42.0, "NEMA 17"), "N23": ("square", 57.0, "NEMA 23"),
           "N34": ("square", 86.0, "NEMA 34"), "S42": ("square", 42.0, "42 mm"),
           "R42": ("round", 42.0, "Ø42"), "R57": ("round", 57.0, "Ø57")}
_SHAFT_FORMS = {"O": "round", "D": "dflat", "K": "keyed"}


# Each StepperOnline row's product page, for the card's Datasheet link (0.98.2, the owner's D-38 "q4 a"):
# its listing pages (bldc-motor pages 1-5, servo-motor pages 1-10) re-read plainly 2026-12-14, 1.3 s
# apart, no refusal. A row's page is the one listed address that ends in its model.
_SO_SITE = "https://www.omc-stepperonline.com/"
_SO_PAGES = """\
24v-2000rpm-0-062nm-13w-0-91a-round-%D1%8442x43mm-brushless-dc-motor-42blr43-24-01
24v-4000rpm-0-0625nm-26w-1-8a-42x42x40mm-brushless-dc-motor-42bls40-24-01
24v-4000rpm-0-125nm-52-5w-3-4a-42x42x60mm-brushless-dc-motor-42bls60-24-01
24v-3000rpm-0-08nm-25w-1-80a-42x42x46mm-brushless-dc-motor-42bsa46-24-01
24v-3000rpm-0-16nm-50w-3-30a-42x42x62mm-brushless-dc-motor-42bsa62-24-01
36v-3000rpm-0-16nm-50w-2-20a-42x42x62mm-brushless-dc-motor-42bsa62-36-01
24v-3000rpm-0-24nm-75w-4-80a-42x42x78mm-brushless-dc-motor-42bsa78-24-01
48v-3000rpm-0-24nm-75w-2-40a-42x42x78mm-brushless-dc-motor-42bsa78-48-01
24v-3000rpm-0-25nm-79w-4-70a-42x42x101mm-brushless-dc-motor-42bsb101-24-01
48v-3000rpm-0-25nm-79w-2-30a-42x42x101mm-brushless-dc-motor-42bsb101-48-01
24v-3000rpm-0-063nm-20w-1-20a-42x42x41mm-brushless-dc-motor-42bsb41-24-01
24v-3000rpm-0-125nm-39w-2-30a-42x42x61mm-brushless-dc-motor-42bsb61-24-01
48v-3000rpm-0-125nm-39w-1-20a-42x42x61mm-brushless-dc-motor-42bsb61-48-01
24v-3000rpm-0-19nm-60w-3-60a-42x42x81mm-brushless-dc-motor-42bsb81-24-01
48v-3000rpm-0-19nm-60w-1-80a-42x42x81mm-brushless-dc-motor-42bsb81-48-01
24v-3000rpm-0-04nm-13w-1-00a-42x43mm-brushless-dc-motor-42bya43-24-01
24v-3000rpm-0-08nm-25w-1-80a-42x51mm-brushless-dc-motor-42bya51-24-01
24v-3000rpm-0-16nm-50w-3-30a-42x73mm-brushless-dc-motor-42bya73-24-01
12v-3000rpm-0-16nm-50w-5-90a-57x57x53-5mm-brushless-dc-motor-57bya54-12-01
24v-3000rpm-0-16nm-50w-2-90a-57x57x53-5mm-brushless-dc-motor-57bya54-24-01
24v-3000rpm-0-32nm-101w-5-70a-57x57x73-5mm-brushless-dc-motor-57bya74-24-01
36v-3000rpm-0-32nm-101w-3-80a-57x73-5mm-brushless-dc-motor-57bya74-36-01
36v-3000rpm-0-45nm-141w-5-40a-57x57x93-5mm-brushless-dc-motor-57bya94-36-01
48v-3000rpm-0-45nm-141w-4-00a-57x57x93-5mm-brushless-dc-motor-57bya94-48-01
48v-3000rpm-0-6nm-188w-5-40a-57x57x113-5mm-brushless-dc-motor-57bya114-48-01
48v-3000rpm-0-57nm-179w-5-10a-57x57x113-5mm-brushless-dc-motor-57byb114-48-01
12v-3000rpm-0-16nm-50w-6-70a-57x57x53-5mm-brushless-dc-motor-57byb54-12-01
24v-3000rpm-0-16nm-50w-3-10a-57x57x53-5mm-brushless-dc-motor-57byb54-24-01
24v-3000rpm-0-29nm-91w-5-20a-57x57x73-5mm-brushless-dc-motor-57byb74-24-01
36v-3000rpm-0-29nm-91w-3-50a-57x57x73-5mm-brushless-dc-motor-57byb74-36-01
36v-3000rpm-0-41nm-129w-4-90a-57x57x93-5mm-brushless-dc-motor-57byb94-36-01
48v-3000rpm-0-41nm-129w-3-70a-57x57x93-5mm-brushless-dc-motor-57byb94-48-01
36v-4000rpm-0-11nm-46w-2-0a-%D1%8457x49mm-brushless-dc-motor-57blr50-36-01
24v-3500rpm-0-47nm-172w-10-4a-57x69mm-brushless-dc-motor-57blr70-24-02
36v-4300rpm-0-22nm-99w-4-2a-%D1%8457x69mm-brushless-dc-motor-57blr70-36-01
36v-4000rpm-0-44nm-184w-7-3a-%D1%8457x109mm-brushless-dc-motor-57blr110-36-01
24v-4000rpm-0-16nm-67w-4-1a-%D1%8457x53-5mm-brushless-dc-motor-57bly54-24-01
36v-3000rpm-0-6nm-188w-7-20a-57x57x100mm-brushless-dc-motor-57bsa100-36-01
48v-3000rpm-0-6nm-188w-5-40a-57x57x100mm-brushless-dc-motor-57bsa100-48-01
24v-3000rpm-0-2nm-63w-3-60a-57x57x58mm-brushless-dc-motor-57bsa58-24-01
36v-3000rpm-0-4nm-126w-4-80a-57x57x79mm-brushless-dc-motor-57bsa79-36-01
36v-3000rpm-0-6nm-188w-7-20a-57x57x116mm-brushless-dc-motor-57bsd116-36-01
48v-3000rpm-0-6nm-188w-5-40a-57x57x116mm-brushless-dc-motor-57bsd116-48-01
24v-3000rpm-0-3nm-94w-5-40a-57x57x76mm-brushless-dc-motor-57bsd76-24-01
36v-3000rpm-0-3nm-94w-3-60a-57x57x76mm-brushless-dc-motor-57bsd76-36-01
36v-3000rpm-0-45nm-141w-5-40a-57x57x96mm-brushless-dc-motor-57bsd96-36-01
24v-3000rpm-0-35nm-110w-6-20a-86x86x70mm-brushless-dc-motor-86bsa70-24-01
48v-3000rpm-1-4nm-440w-11-70a-86x86x108mm-brushless-dc-motor-86bsa108-48-01
48v-3000rpm-2-1nm-660w-17-10a-86x86x135mm-brushless-dc-motor-86bsa135-48-01
nema-23-integrated-easy-servo-motor-90w-3000rpm-0-3nm-42-49oz-in-20-50vdc-brushless-dc-servo-motor-isv57t-090
nema-23-integrated-easy-servo-motor-180w-3000rpm-0-6nm-84-98oz-in-20-50vdc-brushless-dc-servo-motor-isv57t-180
nema-23-integrated-easy-servo-motor-90w-3000rpm-0-3nm-42-49oz-in-20-50vdc-servo-motor-short-shaft-isv57t-090s
nema-23-integrated-easy-servo-motor-130w-3000rpm-0-45nm-63-73oz-in-20-50vdc-servo-motor-short-shaft-isv57t-130s
nema-23-integrated-easy-servo-motor-180w-3000rpm-0-6nm-84-98oz-in-20-50vdc-servo-motor-short-shaft-isv57t-180s
ids-series-400w-canopen-rs485-pulse-integrated-dc-servo-motor-1-27nm-179-85oz-in-17-bit-absolute-encoder-ids-c60ap-48v400w
ids-series-400w-ethercat-integrated-dc-servo-motor-1-27nm-179-85oz-in-17-bit-absolute-encoder-ip54-ids-ec60ap-48v400w
a6-series-100w-ethercat-ac-servo-motor-kit-3000rpm-0-32nm-17-bit-absolute-encoder-ip67-a6-ec100l2a1-m17
a6-series-400w-ethercat-ac-servo-motor-kit-3000rpm-1-27nm-17-bit-absolute-encoder-ip67-a6-ec400h2a1-m17
a6-series-750w-ethercat-ac-servo-motor-kit-3000rpm-2-39nm-17-bit-absolute-encoder-ip67-a6-ec750h2a1-m17
a6-series-1000w-ethercat-ac-servo-motor-kit-3000rpm-3-18nm-17-bit-absolute-encoder-ip67-a6-ec1000h2a1-m17
a6-series-1500w-ethercat-ac-servo-motor-kit-3000rpm-4-78nm-17-bit-absolute-encoder-ip67-a6-ec1500h2a1-m17
a6h-series-850w-ethercat-ac-servo-motor-kit-1500rpm-5-39nm-17-bit-absolute-encoder-ip67-a6h-ec850h2a1-m17
a6h-series-1300w-ethercat-ac-servo-motor-kit-1500rpm-8-34nm-17-bit-absolute-encoder-ip67-a6h-ec1300h2a1-m17
a6h-series-1800w-ethercat-ac-servo-motor-kit-1500rpm-11-50nm-17-bit-absolute-encoder-ip67-a6h-ec1800h3a1-m17
a6-series-2000w-ethercat-ac-servo-motor-kit-3000rpm-6-37nm-17-bit-absolute-encoder-ip67-a6-ec2000h3a1-m17
a6-series-2500w-ethercat-ac-servo-motor-kit-3000rpm-7-96nm-17-bit-absolute-encoder-ip67-a6-ec2500h3a1-m17
a6h-series-2900w-ethercat-ac-servo-motor-kit-1500rpm-18-60nm-17-bit-absolute-encoder-ip67-a6h-ec2900h3a1-m17
dsy-series-100w-canopen-dc-servo-motor-24-70vdc-0-318nm-3000rpm-17-bit-incremental-encoder-ip65-dsy-c100l2a2-m17s
dsy-series-200w-canopen-dc-servo-motor-24-70vdc-0-637nm-3000rpm-17-bit-incremental-encoder-ip65-dsy-c200l2a2-m17s
dsy-series-400w-canopen-dc-servo-motor-24-70vdc-1-27nm-3000rpm-17-bit-incremental-encoder-ip65-dsy-c400l2a2-m17s
dsy-series-750w-canopen-dc-servo-motor-24-70vdc-2-39nm-3000rpm-17-bit-incremental-encoder-ip65-dsy-c750l2a2-m17s
dsy-series-1000w-canopen-dc-servo-motor-24-70vdc-3-20nm-3000rpm-17-bit-incremental-encoder-ip65-dsy-c1000l2a2-m17s
t6-series-400w-ac-servo-motor-kit-3000rpm-1-27nm-23-bit-encoder-ip67-t6-rs400h2a1-m23
t6-series-750w-ac-servo-motor-kit-3000rpm-2-39nm-23-bit-encoder-ip67-t6-rs750h2a1-m23
t6-series-1000w-ac-servo-motor-kit-3000rpm-3-18nm-23-bit-encoder-ip67-t6-rs1000h2a1-m23
t6-series-400w-ac-servo-motor-kit-3000rpm-1-27nm-17-bit-encoder-ip65-t6-rs400h2a3-m17s
t6-series-750w-ac-servo-motor-kit-3000rpm-2-39nm-17-bit-encoder-ip65-t6-rs750h2a3-m17s
t6-series-1000w-ac-servo-motor-kit-3000rpm-3-19nm-17-bit-encoder-ip65-t6-rs1000h2a3-m17s
"""


def _so_page(model: str) -> str:
    hits = [s for s in _SO_PAGES.split() if s.endswith("-" + model.lower())]
    assert len(hits) == 1, (model, hits)
    return _SO_SITE + hits[0]


def _so_bldc(line: str) -> "BLDC":
    model, v, a, w, rpm, nm, body_len, frame, form, d, out = line.split(",")
    src = f"StepperOnline {model} product page, Specifications (read 2026-12-14)"
    body, size, label = _FRAMES[frame]
    face = Face(body=body, body_size=size, body_len=float(body_len) if body_len else None, source=src,
                note="hole pattern not read yet (the page's drawing)")
    shaft = Shaft(_SHAFT_FORMS[form], d=float(d), out=(float(out), float(out)), source=src,
                  note={"D": "flat depth not on the page", "K": "key size not on the page"}.get(form, ""))
    return BLDC(model.lower(), f"{label} StepperOnline {model}, {v} V", None, None, float(a), None, None,
                None, src, face=face, output=shaft, volts=float(v), rated_nm=float(nm), rated_rpm=float(rpm),
                rated_w=float(w), datasheet=_so_page(model))


BLDCS: list = [_so_bldc(line) for line in _SO_BLDC_ROWS.splitlines() if line]

# StepperOnline's servo motors, DC and AC, one row per motor (the owner, 2026-12-14): each row
# verbatim from its product page's Specifications (read 2026-12-14, 103 listings; the used-stock
# DSY-RS200 listing left out). The same motor sold with another bus (EC EtherCAT, PN pulse, RS
# RS485, C CANopen), STO or a brake (B1/B2/B3) is one row; its listings are named in the note.
# Fields: model, input voltage, rated V, W, rated rpm, rated N·m, peak rpm, peak N·m, frame (square,
# mm), body length, shaft Ø, shaft length, IP, integrated (Y/N), the other listings, a note. The
# pages print no shaft form (round, D or keyed), so a servo has its size only and no bore.
_SO_SERVO_ROWS = """\
ISV57T-090,20-50VDC,,90,3000,0.3,4000,0.8,57,108,8,33,20,Y,,
ISV57T-180,20-50VDC,,180,3000,0.6,4000,1.1,57,148,8,33,20,Y,,
ISV57T-090S,20-50VDC,,90,3000,0.3,4000,0.8,57,108,8,21,20,Y,,
ISV57T-130S,20-50VDC,,130,3000,0.45,4000,1.1,57,128,8,21,20,Y,,
ISV57T-180S,20-50VDC,,180,3000,0.6,4000,1.1,57,148,8,21,20,Y,,
IDS-C60AP-48V400W,48VDC,,400,3000,1.27,3600,,60,108.9,14,30,54,Y,IDS-C60BP-48V400W,the brake listing (IDS-C60BP) is 145 mm long
IDS-EC60AP-48V400W,48VDC,,400,3000,1.27,3600,,60,110,14,30,54,Y,,
A6-EC100L2A1-M17,220VAC,,100,3000,0.32,6000,1.12,40,,8,,67,N,A6-RS100L2A1-M17;A6-EC100L2B1-M17;A6-RS100L2B1-M17,
A6-EC400H2A1-M17,220VAC,,400,3000,1.27,6000,4.45,60,,14,,67,N,A6-EC400H2A1-M17-STO;A6-PN400H2A1-M17;A6-PN400H2A1-M17-STO;A6-RS400H2A1-M17;A6-EC400H2B1-M17;A6-EC400H2B1-M17-STO;A6-PN400H2B1-M17;A6-PN400H2B1-M17-STO;A6-RS400H2B1-M17,
A6-EC750H2A1-M17,220VAC,,750,3000,2.39,6000,8.36,80,,19,,67,N,A6-EC750H2A1-M17-STO;A6-PN750H2A1-M17;A6-PN750H2A1-M17-STO;A6-RS750H2A1-M17;A6-EC750H2B1-M17;A6-EC750H2B1-M17-STO;A6-PN750H2B1-M17;A6-PN750H2B1-M17-STO;A6-RS750H2B1-M17,
A6-EC1000H2A1-M17,220VAC,,1000,3000,3.18,6000,11.13,80,,19,,67,N,A6-EC1000H2A1-M17-STO;A6-PN1000H2A1-M17;A6-PN1000H2A1-M17-STO;A6-RS1000H2A1-M17;A6-EC1000H2B1-M17;A6-EC1000H2B1-M17-STO;A6-PN1000H2B1-M17;A6-PN1000H2B1-M17-STO;A6-RS1000H2B1-M17,the five brake listings (H2B1) print 3.81 N·m rated; 3.18 is the other listings' and 1000 W at 3000 rpm
A6-EC1500H2A1-M17,220VAC,,1500,3000,4.78,6000,14.34,100,,24,,67,N,A6-RS1500H2A1-M17;A6-EC1500H2B1-M17;A6-RS1500H2B1-M17,
A6H-EC850H2A1-M17,220VAC,,850,1500,5.39,3000,13.5,130,,22,,67,N,A6H-RS850H2A1-M17;A6H-EC850H2B1-M17;A6H-RS850H2B1-M17,
A6H-EC1300H2A1-M17,220VAC,,1300,1500,8.34,3000,24.84,130,,22,,67,N,A6H-RS1300H2A1-M17;A6H-EC1300H2B1-M17;A6H-RS1300H2B1-M17,
A6H-EC1800H3A1-M17,380VAC,,1800,1500,11.5,3000,28.75,130,,22,,67,N,A6H-RS1800H3A1-M17;A6H-EC1800H3B1-M17;A6H-RS1800H3B1-M17,
A6-EC2000H3A1-M17,380VAC,,2000,3000,6.37,6000,19.1,100,,24,,67,N,A6-RS2000H3A1-M17;A6-EC2000H3B1-M17;A6-RS2000H3B1-M17,
A6-EC2500H3A1-M17,380VAC,,2500,3000,7.96,6000,26.5,100,,24,,67,N,A6-RS2500H3A1-M17;A6-EC2500H3B1-M17;A6-RS2500H3B1-M17,
A6H-EC2900H3A1-M17,380VAC,,2900,1500,18.6,3000,46.5,180,,35,,67,N,A6H-RS2900H3A1-M17;A6H-EC2900H3B1-M17;A6H-RS2900H3B1-M17,
DSY-C100L2A2-M17S,24-70VDC,48,100,3000,0.318,4000,0.954,40,,8,,65,N,DSY-RS100L2A2-M17S;DSY-C100L2B2-M17S;DSY-RS100L2B2-M17S,
DSY-C200L2A2-M17S,24-70VDC,48,200,3000,0.637,4000,1.91,60,,14,,65,N,DSY-RS200L2A2-M17S;DSY-C200L2B2-M17S;DSY-RS200L2B2-M17S,
DSY-C400L2A2-M17S,24-70VDC,48,400,3000,1.27,3800,3.81,60,,14,,65,N,DSY-RS400L2A2-M17S;DSY-C400L2B2-M17S;DSY-RS400L2B2-M17S,
DSY-C750L2A2-M17S,24-70VDC,48,750,3000,2.39,3800,7.17,80,,19,,65,N,DSY-RS750L2A2-M17S;DSY-C750L2B2-M17S;DSY-RS750L2B2-M17S,
DSY-C1000L2A2-M17S,24-70VDC,48,1000,3000,3.20,3700,9.60,80,,19,,65,N,DSY-RS1000L2A2-M17S;DSY-C1000L2B2-M17S;DSY-RS1000L2B2-M17S,
T6-RS400H2A1-M23,220VAC,,400,3000,1.27,5000,3.81,60,,14,,67,N,T6-RS400H2B1-M23,
T6-RS750H2A1-M23,220VAC,,750,3000,2.39,5000,7.17,80,,19,,67,N,T6-RS750H2B1-M23,
T6-RS1000H2A1-M23,220VAC,,1000,3000,3.18,5000,9.54,80,,19,,67,N,T6-RS1000H2B1-M23,
T6-RS400H2A3-M17S,220VAC,,400,3000,1.27,5000,3.81,60,,14,,65,N,T6-RS400H2B3-M17S,
T6-RS750H2A3-M17S,220VAC,,750,3000,2.39,5000,7.17,80,,19,,65,N,T6-RS750H2B3-M17S,
T6-RS1000H2A3-M17S,220VAC,,1000,3000,3.19,5000,9.56,80,,19,,65,N,T6-RS1000H2B3-M17S,
"""


def _so_servo(line: str) -> "BLDC":
    (model, supply, v, w, rpm, nm, prpm, pnm, frame, body_len, d, out, ip, integ,
     others, note) = line.split(",")
    src = f"StepperOnline {model} product page, Specifications (read 2026-12-14)"
    face = Face(body="square", body_size=float(frame), body_len=float(body_len) if body_len else None,
                source=src, note="hole pattern not read yet (the page's drawing)")
    notes = ([f"Shaft Length {float(out):g} mm"] if out else []) + [f"IP{ip}", "integrated driver" if integ == "Y" else f"sold as a kit with its {supply} driver"]
    if others:
        notes.append("the same motor: " + ", ".join(others.split(";")))
    if note:
        notes.append(note)
    return BLDC(model.lower(), f"{frame} x {frame} StepperOnline {model} servo, {supply}", None, None, None,
                None, float(pnm) if pnm else None, float(prpm), src, family="Servo", face=face,
                volts=float(v) if v else None, rated_nm=float(nm), rated_rpm=float(rpm), rated_w=float(w),
                supply=supply, shaft=f"{float(d):g} mm",
                note="; ".join(notes), datasheet=_so_page(model))


SO_SERVOS: list = [_so_servo(line) for line in _SO_SERVO_ROWS.splitlines() if line]
# MAD Components' 5010 EEE V2.0, an outrunner: the motor in Berkeley Humanoid Lite's 5010 actuator
# (MotorMount's request, the owner's D-36). One entry, its KVs in the note (the owner's "mad q1 a").
# Its base (stator) face mounts it; the Ø56 can beyond is the rotor and turns. Every figure is MAD's
# drawing MAD-5010-EEE-02.jpg or its product page (both read 2026-12-14); nothing is estimated.
_MAD_5010 = ("MAD Components 5010 EEE V2.0: drawing MAD-5010-EEE-02.jpg and product page "
             "mad-motor.com/products/mad-components-5010-eee (read 2026-12-14)")
# The owner's words (D-36), shown under the source line (the owner's "mad q2 a").
MAD_5010_WARNING = ("5010 is a size class, not a standard part: other makers' 5010 motors have different "
                    "screw patterns, shafts and sizes. This is MAD's 5010 EEE, as used in Berkeley Humanoid "
                    "Lite. For any other 5010, measure your motor and use Custom.")
OUTRUNNERS: list = [
    BLDC("mad-5010-eee-v2", "MAD 5010 EEE V2.0", None, None, None, None, None, None, _MAD_5010,
         face=Face(
             patterns=(HolePattern("M3", 4, "circle", 25.0, start_deg=45.0, hole="tapped", complete=True,
                                   note="thread depth not printed"),
                       HolePattern("M3", 4, "circle", 30.0, start_deg=0.0, hole="tapped", complete=True,
                                   note="thread depth not printed")),
             mount="stator_face", body="round", body_size=56.0, body_len=27.9,
             keepouts=(Keepout(0.0, 0.0, why="the shaft end and its E-clip stand 1.3 mm proud of the base; "
                                             "their diameter isn't printed"),),
             cable=CableExit(225.0, note="about 225°, as drawn (not dimensioned); 150 mm of 16 AWG silicone leads"),
             source=_MAD_5010,
             note="no pilot; 2 more holes are drawn on about Ø18 at 90° and 270°, not dimensioned and not in "
                  "the page's Motor Mounting Holes (their size and purpose aren't printed); the page's "
                  "Motor Size D:56 × 32.7 is 3.5 + 27.9 + 1.3"),
         output=RotorFace(
             patterns=(HolePattern("M3", 2, "circle", 12.0, start_deg=0.0, hole="tapped", complete=True),
                       HolePattern("M3", 2, "circle", 18.0, start_deg=90.0, hole="tapped", complete=True)),
             stub=Shaft("round", d=4.0, out=(3.5, 3.5), source=_MAD_5010,
                        note="past the bell's front; the shaft is 5 mm inside (the page's \"IN: 5 mm\")"),
             od=56.0, source=_MAD_5010, note="the prop adapter: 2 × Ø3.2 on Ø12"),
         mass_g=162.0,
         note="KV 110, 200, 240, 310 or 370 (one motor, five windings); 14 pole pairs; 685ZZ + 695ZZ "
              "bearings; for 6S, 8S or 12S. MAD prints no torque or current.",
         warning=MAD_5010_WARNING,
         datasheet="https://mad-motor.com/products/mad-components-5010-eee"),   # the owner's link (D-38)
]
MOTORS = {m.id: m for m in DC_MOTORS + STEPPERS + SERVOS + BLDCS + SO_SERVOS + OUTRUNNERS}


def get(motor_id: str):
    try:
        return MOTORS[motor_id]
    except (KeyError, TypeError):
        raise MotorError(TEXTS["no_motor"].format(id=motor_id)) from None


def listed(kind: Optional[str] = None, mounted: bool = False) -> list:
    """The motors in order, of one kind, or only those a mount can be built for."""
    return [m for m in MOTORS.values()
            if (kind is None or m.kind == kind) and (not mounted or m.mounted)]


# ── JSON ────────────────────────────────────────────────────────────────────

def _plain(x):
    if is_dataclass(x):
        out = {f.name: _plain(getattr(x, f.name)) for f in fields(x)}
        if isinstance(x, (Shaft, SplineHorn, RotorFace)):
            out["type"] = type(x).__name__
        return out
    if isinstance(x, (tuple, list)):
        return [_plain(v) for v in x]
    return x


def row(m) -> dict:
    """One motor as JSON: every field, its kind, and whether it can be mounted."""
    out = _plain(m)
    out.update(kind=m.kind, mounted=m.mounted, buildable=m.buildable)
    if isinstance(m, DCMotor):
        out["peak_power_w"] = m.peak_power_w
    return out


def table(kind: Optional[str] = None, mounted: bool = False) -> list:
    return [row(m) for m in listed(kind, mounted)]


DATA_JS = "cct_motors_data.js"


def data_js() -> str:
    """static/cct_motors_data.js: the list for the Motor card (cct_motors.js).
    Written by `python -m cct_common.motors`; tests/test_motors.py checks the
    file matches."""
    rows = json.dumps(table(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return ("/* cct_motors_data.js — written by `python -m cct_common.motors` from\n"
            " * cct_common.motors.table(); don't edit by hand. */\n"
            "(function (root) {\n  \"use strict\";\n"
            f"  (root.CCTMotorsData = root.CCTMotorsData || {{}}).rows = {rows};\n"
            "})(typeof window !== \"undefined\" ? window : globalThis);\n")


# ── User input: a face in a link, and a Custom motor ────────────────────────

PORT_ROLES = ("motor", "input")
PORT_PREFIX = "p1."
PORT_MAX = 2000                 # characters in the link
_MAX_PATTERNS = 8
_MAX_HOLES = 64
_MM = (0.0, 1000.0)
_SCREW = re.compile(r"(M\d{1,2}(\.\d)?|#\d{1,2}-\d{2}|\d/\d{1,2}-\d{2})")
BORE_SHAPES = ("round", "dflat", "keyway", "spline")
SHAFT_FORMS = ("round", "dflat", "keyed")      # a Custom motor's shaft
USER = "USER"                                  # a figure the person typed


class _Check:
    """Reads one piece of user input; every refusal is a MotorError with the
    same opening words, naming what was wrong."""

    def __init__(self, text_key: str, field: str):
        self.text_key, self.field = text_key, field

    def bad(self, why: str) -> MotorError:
        return MotorError(TEXTS[self.text_key].format(why=why), self.field)

    def num(self, v, name, lo, hi, none=True, lo_open=True):
        if v is None and none:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                or not (lo < v if lo_open else lo <= v) or not v <= hi:
            raise self.bad(f"{name} is out of range")
        return float(v)

    def mm(self, v, name, none=True):
        return self.num(v, name, *_MM, none=none)

    def deg(self, v, name):
        return self.num(v, name, -360.0, 360.0, lo_open=False)

    def count(self, v, name, hi):
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= hi:
            raise self.bad(f"{name} is out of range")
        return v

    def patterns(self, pats) -> tuple:
        if not isinstance(pats, list) or len(pats) > _MAX_PATTERNS:
            raise self.bad("it has too many hole patterns")
        out = []
        for p in pats:
            if not isinstance(p, list) or len(p) != 9:
                raise self.bad("a hole pattern is damaged")
            screw, count, layout, pitch, across, start, step, hole, hole_d = p
            if screw is not None and (not isinstance(screw, str) or not _SCREW.fullmatch(screw)):
                raise self.bad("a screw size isn't one it knows")
            if layout not in (None, "square", "circle", "rect"):
                raise self.bad("a hole layout isn't one it knows")
            if hole not in ("tapped", "through", "unknown"):
                raise self.bad("a hole kind isn't one it knows")
            pt = HolePattern(screw, self.count(count, "a hole count", _MAX_HOLES), layout,
                             self.mm(pitch, "a pitch"), self.mm(across, "a spacing"),
                             start_deg=self.deg(start, "an angle"), step_deg=self.deg(step, "an angle"),
                             hole=hole, hole_d=self.mm(hole_d, "a hole size"))
            known = pt.count is not None and pt.pitch is not None and (
                layout == "square" or (layout == "rect" and pt.across is not None)
                or (layout == "circle" and pt.start_deg is not None))
            out.append(replace(pt, complete=bool(known)))
        return tuple(out)

    def face(self, f, basis) -> Face:
        if not isinstance(f, dict) or set(f) - {"p", "pd", "ph"}:
            raise self.bad("its face is damaged")
        return Face(patterns=self.patterns(f.get("p", [])), pilot_d=self.mm(f.get("pd"), "the pilot"),
                    pilot_h=self.mm(f.get("ph"), "the pilot's height"), source=basis.lower(), basis=basis)

    def bore(self, b) -> Optional[dict]:
        if b is None:
            return None
        if not isinstance(b, dict) or set(b) - {"bore", "bore_shape", "bore_flat", "key_w", "spline"}:
            raise self.bad("its bore is damaged")
        if b.get("bore_shape") not in BORE_SHAPES:
            raise self.bad("its bore shape isn't one it knows")
        sp = b.get("spline")
        if sp is not None:
            if not isinstance(sp, dict) or set(sp) != {"teeth", "module", "pressure_deg"}:
                raise self.bad("its spline is damaged")
            sp = {"teeth": self.count(sp["teeth"], "a tooth count", 200),
                  "module": self.mm(sp["module"], "a module", False),
                  "pressure_deg": self.num(sp["pressure_deg"], "a pressure angle", 0.0, 60.0, False)}
            if sp["teeth"] < 3:
                raise self.bad("a tooth count is out of range")
        return {k: (v if k == "bore_shape" else sp if k == "spline" else self.mm(v, "a bore size", False))
                for k, v in b.items()}


def _face_json(face: Face) -> dict:
    return {"pd": face.pilot_d, "ph": face.pilot_h,
            "p": [[p.screw, p.count, p.layout, p.pitch, p.across, p.start_deg, p.step_deg, p.hole, p.hole_d]
                  for p in face.patterns]}


@dataclass(frozen=True)
class Port:
    """What a calling app connects to: a motor's face and shaft (role
    "motor"), or the app's own input face (role "input": the pilot is a
    recess, and bore is its Bore Shape fields, as Shaft.bore() gives)."""
    role: str
    face: Face
    bore: Optional[dict] = None
    motor: Optional[str] = None             # the motor's id, when there is one

    def to_link(self) -> str:
        d = {"r": self.role, "m": self.motor, "b": self.bore, "f": _face_json(self.face)}
        raw = json.dumps(d, separators=(",", ":")).encode()
        return PORT_PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")

    @classmethod
    def from_link(cls, text: str) -> "Port":
        """A Port read back from a link: user input, so every field is checked."""
        c = _Check("bad_port", "port")
        if not isinstance(text, str) or not text.startswith(PORT_PREFIX) or len(text) > PORT_MAX:
            raise c.bad("it isn't a motor face")
        try:
            body = text[len(PORT_PREFIX):]
            d = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        except (ValueError, TypeError):
            raise c.bad("it is damaged") from None
        if not isinstance(d, dict) or set(d) - {"r", "m", "b", "f"} or d.get("r") not in PORT_ROLES:
            raise c.bad("it is damaged")
        motor = d.get("m")
        if motor is not None and motor not in MOTORS:
            raise c.bad("its motor isn't in the motor list")
        if "f" not in d:
            raise c.bad("it is damaged")
        return cls(d["r"], c.face(d["f"], SEC), c.bore(d.get("b")), motor)


def port(m, role: str = "motor") -> Port:
    """A motor's own Port, for a link."""
    if m.face is None:
        raise MotorError(f"{m.name}: its face isn't in the motor list yet.")
    bore = None
    if isinstance(m.output, Shaft):
        try:
            bore = m.output.bore()
        except MotorError:
            pass
    return Port(role, m.face, bore, m.id)


def custom(d: dict):
    """The Custom motor: the figures the person typed (or a listed motor's,
    edited: based_on names it), checked as user input. Its basis is USER, so
    it is never `mounted`; an app builds from it and says the figures are
    the person's.

    {"kind": "dc", "free_rpm", "stall_nm"}  or  {"kind": "stepper", "holding_nm"},
    plus "name", "based_on", "face" (Port's face JSON) and "shaft":
    {"form": round|dflat|keyed, "d", "out", "flat", "key_w"}."""
    c = _Check("bad_custom", "motor")
    if not isinstance(d, dict) or set(d) - {"kind", "name", "based_on", "free_rpm", "stall_nm", "holding_nm",
                                            "face", "shaft"}:
        raise c.bad("it is damaged")
    based_on = d.get("based_on")
    if based_on is not None and based_on not in MOTORS:
        raise c.bad("the motor it starts from isn't in the motor list")
    name = d.get("name") or TEXTS["custom_name"]
    if not isinstance(name, str) or len(name) > 80:
        raise c.bad("its name is too long")
    face = c.face(d["face"], USER) if d.get("face") is not None else None
    shaft = None
    s = d.get("shaft")
    if s is not None:
        if not isinstance(s, dict) or set(s) - {"form", "d", "out", "flat", "key_w"} \
                or s.get("form") not in SHAFT_FORMS:
            raise c.bad("its shaft is damaged")
        dia = c.mm(s.get("d"), "the shaft's diameter", False)
        out = c.mm(s.get("out"), "the shaft's length")
        flat = c.mm(s.get("flat"), "the flat") if s["form"] == "dflat" else None
        key_w = c.mm(s.get("key_w"), "the key") if s["form"] == "keyed" else None
        if flat is not None and flat >= dia or key_w is not None and key_w >= dia:
            raise c.bad("the flat or key is wider than the shaft")
        shaft = Shaft(s["form"], d=dia, out=None if out is None else (out, out), flat=flat, key_w=key_w,
                      source="user", basis=USER)
    common = dict(source="user", basis=USER, family="Custom", face=face, output=shaft)
    if d.get("kind") == "dc":
        free = c.num(d.get("free_rpm"), "the free speed", 0.0, 1e6, False)
        stall = c.num(d.get("stall_nm"), "the stall torque", 0.0, 1e5, False)
        return DCMotor("custom", name, 0.0, free, stall, 0.0, 0.0, None, **common)
    if d.get("kind") == "stepper":
        hold = c.num(d.get("holding_nm"), "the holding torque", 0.0, 1e5, False)
        return Stepper("custom", name, hold, 0.0, "", (), "no pull-out curve published", **common)
    raise c.bad("its kind isn't dc or stepper")


if __name__ == "__main__":
    from pathlib import Path
    (Path(__file__).with_name("static") / DATA_JS).write_bytes(data_js().encode("utf-8"))

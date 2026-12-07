"""keys.py — standard parallel keys for a keyed bore, and the check that a
keyway fits one (0.90.0; the owner, 2026-12-03/04: "it shoudl be in common
code", "standad keyways should already be coded in pulleys", "keyway all a,
wording ok").

Two tables, both by shaft diameter, each row "over d1, up to and including
d2" (so an 8 mm shaft takes the 2 × 2 key, as Pulley and Sprocket do):

- ISO773: metric parallel keys, ISO 773 / DIN 6885-1 (normal form): key
  b × h, shaft depth t1, hub depth t2, corner radius r (its max). The rows
  are Timing Pulley Generator's "ISO Key" table and Sprocket's iso773_key
  (W, t2 and r), with h and t1 added, checked against Machinery's Handbook:
  every value agrees but two r, which the book gives as 0.40 for shafts over
  30 up to 38 mm and 0.60 over 65 up to 75 mm (the apps had 0.25 and 0.40).
- B17_1: inch square keys, ANSI/ASME B17.1, shafts over 5/16" up to 6 1/2";
  the hub keyseat is H/2 deep.

Depth, in every app, is the hub cut past the bore wall at the keyway's
centreline (the apps' key_h). The page default and the Auto-fix cut t2 + r,
rounded half up to 0.1 mm, as Pulley's ISO Key does (Q3); an inch key's cut
is H/2, to 0.01 mm.

keyway_off_standard() is the warning (never a refusal: a custom key is
allowed) for /check and the page, on every app with keyed bores. Field
names stay in the app: it maps each KeyFix onto its own fields, as with
cct_common.screws.hub_hole_too_big.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

INCH = 25.4

# The source the tables cite (Q1: Machinery's Handbook, the owner's copy,
# read 2026-12-04). SOURCE_PENDING is True only while a placeholder is left.
SOURCE = ("Machinery's Handbook, 27th edition (Industrial Press, 2004), \"Keys and Keyseats\": "
          "Table 12, British Standard Metric Keyways for Square and Rectangular Parallel Keys, "
          "BS 4235:Part 1:1972 (1986), p. 2376 (the ISO R773 sizes); "
          "Table 1, Key Size Versus Shaft Diameter, ANSI B17.1-1967 (R1998), p. 2363")
SOURCE_PENDING = "<" in SOURCE

# ISO 773 / DIN 6885-1: (largest shaft in the row, b, h, t1, t2, r), mm.
ISO773 = (
    (8, 2, 2, 1.2, 1.0, 0.16), (10, 3, 3, 1.8, 1.4, 0.16), (12, 4, 4, 2.5, 1.8, 0.16),
    (17, 5, 5, 3.0, 2.3, 0.25), (22, 6, 6, 3.5, 2.8, 0.25), (30, 8, 7, 4.0, 3.3, 0.25),
    (38, 10, 8, 5.0, 3.3, 0.40), (44, 12, 8, 5.0, 3.3, 0.40), (50, 14, 9, 5.5, 3.8, 0.40),
    (58, 16, 10, 6.0, 4.3, 0.40), (65, 18, 11, 7.0, 4.4, 0.40), (75, 20, 12, 7.5, 4.9, 0.60),
    (85, 22, 14, 9.0, 5.4, 0.60), (95, 25, 14, 9.0, 5.4, 0.60), (110, 28, 16, 10.0, 6.4, 0.60),
    (130, 32, 18, 11.0, 7.4, 0.60),
)
ISO773_FIRST_OVER = 6            # the table starts at shafts over 6 mm

# ANSI B17.1 square keys: (shaft over, up to and including, key W = H), inches.
B17_1 = (
    (5 / 16, 7 / 16, 3 / 32), (7 / 16, 9 / 16, 1 / 8), (9 / 16, 7 / 8, 3 / 16), (7 / 8, 5 / 4, 1 / 4),
    (5 / 4, 11 / 8, 5 / 16), (11 / 8, 7 / 4, 3 / 8), (7 / 4, 9 / 4, 1 / 2), (9 / 4, 11 / 4, 5 / 8),
    (11 / 4, 13 / 4, 3 / 4), (13 / 4, 15 / 4, 7 / 8), (15 / 4, 9 / 2, 1.0), (9 / 2, 11 / 2, 5 / 4),
    (11 / 2, 13 / 2, 3 / 2),
)

WIDTH_TOL_MM = 0.05              # a width this close to the row's is the standard key
DEPTH_UNDER_MM = 0.05            # a hub cut may be this much under t2 (or H/2) ...
DEPTH_OVER_MM = 0.15             # ... and this much past t2 + r
INCH_BORE_TOL_MM = 0.01          # 27 mm and 100 mm sit 0.0125 mm off 1 1/16" and 3 15/16"
MAX_FIXES = 3


def _half_up(x: float, places: int, nudge: float = 0.0) -> float:
    """Half up, as the pages' Math.round (Python's round() halves to even).
    The page default has no nudge, so it rounds exactly as the page does; an
    exact half in inches (3.175 mm is 317.4999... hundredths) takes one."""
    k = 10 ** places
    return math.floor(x * k + 0.5 + nudge) / k


def _mm(x: float) -> str:
    """A length in the messages: to 0.01 mm, half up."""
    return f"{_half_up(x, 2, 1e-6):.2f}"


def inch_label(inches: float) -> str:
    """1/8" , 1" , 1 1/4" : to the nearest 1/64"."""
    n = round(inches * 64)
    whole, part = divmod(n, 64)
    if part:
        g = math.gcd(part, 64)
        frac = f"{part // g}/{64 // g}"
        return f'{whole} {frac}"' if whole else f'{frac}"'
    return f'{whole}"'


@dataclass(frozen=True)
class StdKey:
    system: str                  # "iso773" | "b17.1"
    over_mm: float               # the row's shafts: over this ...
    upto_mm: float               # ... up to and including this
    w_mm: float                  # key width b (W)
    h_mm: float                  # key height h (H)
    hub_depth_mm: float          # t2, or H/2
    shaft_depth_mm: Optional[float]   # t1 (metric); None for inch
    r_mm: float                  # the keyway's corner radius (metric; 0 for inch)
    name: str                    # "2 × 2 mm" | '1/8"'

    @property
    def cut_mm(self) -> float:
        """The hub cut the page fills and the Auto-fix sets: t2 + r to 0.1 mm
        (Pulley's ISO Key), or H/2 to 0.01 mm."""
        if self.system == "iso773":
            return _half_up(self.hub_depth_mm + self.r_mm, 1)
        return _half_up(self.hub_depth_mm, 2, 1e-6)


def _iso_row(i: int) -> StdKey:
    upto, b, h, t1, t2, r = ISO773[i]
    over = ISO773_FIRST_OVER if i == 0 else ISO773[i - 1][0]
    return StdKey("iso773", over, upto, b, h, t2, t1, r, f"{b} × {h} mm")


def _inch_row(i: int) -> StdKey:
    over, upto, w = B17_1[i]
    return StdKey("b17.1", over * INCH, upto * INCH, w * INCH, w * INCH, w * INCH / 2, None, 0.0,
                  inch_label(w))


def standard_key(bore_mm: float, system: str = "iso773") -> Optional[StdKey]:
    """The standard key for a shaft of this diameter, or None outside the
    table (ISO 773: over 6 up to 130 mm; B17.1: over 5/16" up to 6 1/2")."""
    if system == "iso773":
        rows = [_iso_row(i) for i in range(len(ISO773))]
    elif system == "b17.1":
        rows = [_inch_row(i) for i in range(len(B17_1))]
    else:
        raise ValueError(f"unknown key system {system!r}; 'iso773' or 'b17.1'")
    for k in rows:
        if k.over_mm < bore_mm <= k.upto_mm:
            return k
    return None


def iso773_key(bore_mm: float) -> Optional[dict]:
    """The page default (Pulley's ISO Key, Sprocket's auto-follow): width `w`,
    hub depth `depth` (t2 + r, to 0.1 mm), t2, r and the row's shaft range
    (`over`, `upto`]. Shafts up to 6 mm take the first row's key, as both
    apps did; None past the table (130 mm), as Sprocket did (Q7)."""
    over = ISO773_FIRST_OVER
    for upto, w, _h, _t1, t2, r in ISO773:
        if bore_mm <= upto:
            return {"w": w, "t2": t2, "r": r, "depth": _half_up(t2 + r, 1), "over": over, "upto": upto}
        over = upto
    return None


def inch_bore(bore_mm: float) -> Optional[str]:
    """The inch size a bore is (a 1/16" multiple, within 0.01 mm), else None."""
    if bore_mm <= 0:
        return None
    n = round(bore_mm / INCH * 16)
    if n <= 0 or abs(n * INCH / 16 - bore_mm) > INCH_BORE_TOL_MM:
        return None
    return inch_label(n / 16)


@dataclass(frozen=True)
class KeyFix:
    """One Auto-fix option: the keyway to cut, for the app to put in its own fields."""
    key_w_mm: float
    key_h_mm: float
    label: str                   # the owner's words: "Standard key 2 × 2 mm (ISO 773)", ...
    system: str                  # the key's: "iso773" | "b17.1"


@dataclass(frozen=True)
class KeywayOffStandard:
    code: str                    # "key_width" | "key_depth"
    message: str                 # the warning, the owner's words (2026-12-04)
    standard: StdKey             # the key the message names
    fixes: tuple = ()            # up to three KeyFix, the recommended first


def _long(k: StdKey) -> str:
    return f"{k.name} key (ISO 773 / DIN 6885-1)" if k.system == "iso773" else f"{k.name} key (ANSI B17.1)"


def _short(k: StdKey) -> str:
    return f"{k.name} key (ISO 773)" if k.system == "iso773" else f"{k.name} key (B17.1)"


def _fix(k: StdKey) -> KeyFix:
    label = f"Standard key {k.name} (ISO 773)" if k.system == "iso773" else f"Inch key {k.name} (B17.1)"
    return KeyFix(k.w_mm, k.cut_mm, label, k.system)


def _keep_width(key_w_mm: float, k: StdKey) -> KeyFix:
    return KeyFix(key_w_mm, k.cut_mm, f"Keep {key_w_mm:g} mm wide, cut {_mm(k.cut_mm)} mm deep", k.system)


def _depth_ok(k: StdKey, key_h_mm: float) -> bool:
    return k.hub_depth_mm - DEPTH_UNDER_MM - 1e-9 <= key_h_mm <= k.hub_depth_mm + k.r_mm + DEPTH_OVER_MM + 1e-9


def keyway_off_standard(*, part: str, bore_mm: float, key_w_mm: float,
                        key_h_mm: float) -> Optional[KeywayOffStandard]:
    """Why a keyway won't take the standard key for its bore, or None.

    The width passes when it is the ISO 773 or the B17.1 key's for the bore
    (within 0.05 mm; Q2), the depth when it is from t2 (H/2) less 0.05 to
    t2 + r plus 0.15 mm (Q3: plain t2, Pulley's and Sprocket's t2 + r and
    B17.1's H/2 all pass). None outside both tables (Q7) or without a bore.
    An inch bore (inch_bore) names and offers the B17.1 key first (Q4);
    printed parts take the same check (Q5).

    `fixes`, up to three, the recommended first; the bore is never one:
    - width: the bore's own system's key, then the other system's;
    - depth: keep the width at that key's cut, then the other keys."""
    if bore_mm <= 0 or key_w_mm <= 0:
        return None
    iso, inch = standard_key(bore_mm, "iso773"), standard_key(bore_mm, "b17.1")
    if iso is None and inch is None:
        return None
    named_inch = inch_bore(bore_mm)
    own = inch if (named_inch and inch) else (iso or inch)
    other = iso if own is inch else inch
    keys = [k for k in (own, other) if k is not None]
    prefix = f"{part}: " if part else ""
    shaft = f"Ø{_mm(bore_mm)} mm" + (f" ({named_inch})" if named_inch else "")

    def say(text: str) -> str:
        text = prefix + text
        return text if prefix else text[:1].upper() + text[1:]

    def capped(fixes):
        out = []
        for f in fixes:
            if all((abs(f.key_w_mm - g.key_w_mm) > 1e-9 or abs(f.key_h_mm - g.key_h_mm) > 1e-9) for g in out):
                out.append(f)
        return tuple(out[:MAX_FIXES])

    fits = [k for k in keys if abs(key_w_mm - k.w_mm) <= WIDTH_TOL_MM + 1e-9]
    if not fits:
        message = say(f"a {shaft} shaft takes a {_long(own)}, cut {_mm(own.w_mm)} mm wide and "
                      f"{_mm(own.cut_mm)} mm deep in the hub. This keyway is {_mm(key_w_mm)} × {_mm(key_h_mm)} mm, "
                      f"so a standard key won't fit it. Use the standard keyway, or keep yours if your "
                      f"shaft's key is not standard.")
        return KeywayOffStandard("key_width", message, own, capped([_fix(k) for k in keys]))
    k = fits[0]
    if _depth_ok(k, key_h_mm):
        return None
    cut = f"{_mm(k.hub_depth_mm)}–{_mm(k.cut_mm)}" if _mm(k.cut_mm) != _mm(k.hub_depth_mm) else _mm(k.cut_mm)
    message = say(f"the {_mm(key_w_mm)} mm keyway is {_mm(key_h_mm)} mm deep; a {_short(k)} seats in a hub "
                  f"cut {cut} mm deep. Too deep weakens the hub and lets the key rock; too shallow and the "
                  f"key won't go in.")
    return KeywayOffStandard("key_depth", message, k,
                             capped([_keep_width(key_w_mm, k)] + [_fix(x) for x in keys if x is not k]))

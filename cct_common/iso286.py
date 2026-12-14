"""
iso286.py — ISO 286 limits and fits: the tolerance grades and fundamental
deviations the spline fits name (ISO 14's H7 / H9 / H10 holes and f7 / d10 /
a11 shafts), and the transition and interference holes K, M, N and P
(grades 6 to 8; 0.94.3, Cycloidal's D-20: a machined disc's bore drawn at its
nominal size with its class, M7 or N7), shared by the CCT tools.

    from cct_common import iso286

    iso286.limits(23, "H7")     # (0.0, 0.021)   lower, upper deviation in mm
    iso286.limits(23, "f7")     # (-0.041, -0.020)
    iso286.middle(23, "f7")     # -0.0305        the middle of the zone
    iso286.limits(21, "N7")     # (-0.028, -0.007)

Holes K, M, N and P take their upper deviation ES from the shaft k, m, n, p's
lower deviation ei with the sign changed, plus Delta = IT(n) - IT(n-1) for
K, M and N up to grade 8 and for P up to grade 7 (ISO 286-2's special rule;
Delta is 0 for sizes up to 3 mm). Other grades of these letters, and R and
beyond, aren't here (ValueError).

Values are ISO 286-2's tables (µm) for nominal sizes up to 180 mm, which covers
ISO 14's splines (D to 125 mm). ISO 286 isn't in the project's PDF folder;
these are the standard's published table values, cited as such.
"""
from __future__ import annotations

import bisect

# Upper bounds of ISO 286's nominal size steps (mm): a size belongs to the
# first step whose bound it doesn't exceed (e.g. 18 is in "over 10 up to 18").
_STEPS = [3, 6, 10, 18, 30, 50, 80, 120, 180]

# Standard tolerance grades, µm, per step.
_IT = {
    5:  [4, 5, 6, 8, 9, 11, 13, 15, 18],
    6:  [6, 8, 9, 11, 13, 16, 19, 22, 25],
    7:  [10, 12, 15, 18, 21, 25, 30, 35, 40],
    8:  [14, 18, 22, 27, 33, 39, 46, 54, 63],
    9:  [25, 30, 36, 43, 52, 62, 74, 87, 100],
    10: [40, 48, 58, 70, 84, 100, 120, 140, 160],
    11: [60, 75, 90, 110, 130, 160, 190, 220, 250],
}

# Shaft fundamental deviations (upper deviation es), µm, per step. "a" varies
# within the 80-120 and 120-180 steps, so it has its own finer steps below.
_ES = {
    "d": [-20, -30, -40, -50, -65, -80, -100, -120, -145],
    "f": [-6, -10, -13, -16, -20, -25, -30, -36, -43],
    "g": [-2, -4, -5, -6, -7, -9, -10, -12, -14],
    "h": [0, 0, 0, 0, 0, 0, 0, 0, 0],
}
_A_STEPS = [3, 6, 10, 18, 30, 40, 50, 65, 80, 100, 120, 140, 160, 180]
_A_ES = [-270, -270, -280, -290, -300, -310, -320, -340, -360, -380, -410, -460, -520, -580]

# Holes K, M, N, P (0.94.3): the shaft's lower deviation ei, µm, per step
# (k as for grades 4 to 7); the hole's ES is -ei, plus Delta up to the grade
# in _DELTA_TO.
_HOLE_EI = {
    "K": [0, 1, 1, 1, 2, 2, 2, 3, 3],
    "M": [2, 4, 6, 7, 8, 9, 11, 13, 15],
    "N": [4, 8, 10, 12, 15, 17, 20, 23, 27],
    "P": [6, 12, 15, 18, 22, 26, 32, 37, 43],
}
_DELTA_TO = {"K": 8, "M": 8, "N": 8, "P": 7}
_HOLE_GRADES = (6, 7, 8)

SOURCE = "ISO 286-2 tables (limits and fits)"


def _step(size: float, steps=_STEPS) -> int:
    if not 0 < size <= steps[-1]:
        raise ValueError(f"ISO 286 values here cover sizes up to {steps[-1]} mm, not {size:g}")
    return bisect.bisect_left(steps, size)


def it(size: float, grade: int) -> float:
    """Standard tolerance ITgrade for a nominal size, in mm."""
    return _IT[grade][_step(size)] / 1000.0


def delta(size: float, grade: int) -> int:
    """ISO 286-2's Delta for a hole of this grade, µm: IT(grade) - IT(grade - 1),
    0 for sizes up to 3 mm."""
    step = _step(size)
    return 0 if step == 0 else _IT[grade][step] - _IT[grade - 1][step]


def limits(size: float, zone: str) -> tuple[float, float]:
    """(lower, upper) deviations in mm for a zone such as "H7" (hole) or
    "f7" (shaft): capital H is a hole at zero lower deviation; K, M, N, P
    holes (grades 6 to 8) have their upper deviation ES; lower-case a, d, f,
    g, h are shafts with their upper deviation es."""
    letter, grade = zone[0], int(zone[1:])
    if grade not in _IT:
        raise ValueError(f"no ISO 286 values here for zone {zone!r}")
    t = it(size, grade)
    if letter == "H":
        return 0.0, t
    if letter in _HOLE_EI:
        if grade not in _HOLE_GRADES:
            raise ValueError(f"no ISO 286 values here for zone {zone!r}")
        es = -_HOLE_EI[letter][_step(size)] + (delta(size, grade) if grade <= _DELTA_TO[letter] else 0)
        return (es - _IT[grade][_step(size)]) / 1000.0, es / 1000.0
    if letter == "a":
        es = _A_ES[_step(size, _A_STEPS)] / 1000.0
    elif letter in _ES:
        es = _ES[letter][_step(size)] / 1000.0
    else:
        raise ValueError(f"no ISO 286 values here for zone {zone!r}")
    return es - t, es


def middle(size: float, zone: str) -> float:
    """The middle of a zone, as a deviation from the nominal size (mm)."""
    lo, hi = limits(size, zone)
    return (lo + hi) / 2.0

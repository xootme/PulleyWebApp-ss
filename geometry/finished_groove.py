"""
finished_groove.py — one tooth groove on the finished pulley, the same for every file and view.

ISO 5294 Table 2 (imperial) and ISO 13050 Tables 14, 23 and 32 (HTD, RPP, STD) give the groove as
it is on the finished pulley: straight distances from the groove's centre line, under the curved
outside diameter. So these grooves are drawn there directly. They used to be drawn on a flat strip
and bent round the pulley (pulley_geometry.wrap_groove_to_pulley), which made every one narrower
towards its floor and its sides less steep, most at few teeth: XL 10T's floor was 0.99 mm wide where
the standard says 1.32 (measured 2026-12-24). S2M, S3M and S5M are our own numbers,
scaled from S8M, and GT 5M's are Gates' tooth: drawn the same way (the owner, 2026-12-25), so all STD
belts are one kind and GT 5M's tooth fits. The other GT, T and AT are still bent: no table of theirs
has been read.

groove_on_pulley() is the one way to a groove for the exporters, the previews and the checks.
"""
import math

from geometry.pulley_geometry import (
    PULLEY_SPECS, _build_groove_points, _filter_min_spacing, generate_profile_groove,
    wrap_groove_to_pulley,
)

STRAIGHT = frozenset({
    'MXL', 'XL', 'L', 'H', 'XH', 'XXH', '3M', '5M', '8M', '14M', '20M',
    'R3M', 'R5M', 'R8M', 'R14M', 'R20M', 'S2M', 'S3M', 'S5M', 'S8M', 'S14M', 'GT5M',
})
LAND_MIN_MM = 0.02          # what Loose must leave of the outside diameter between two grooves


def groove_on_pulley(family, key, num_teeth, clearance_mm, print_extra_mm, backlash_mm):
    """(points, R_OD, edge_a): the groove at 12 o'clock from left to right as (x, y) mm round the
    pulley's centre, its ends on the outside radius R_OD, and the angle edge_a of its right end.
    3D print compensation moves every surface print_extra_mm into the material, R_OD too."""
    spec = PULLEY_SPECS[key]
    if key not in STRAIGHT:
        flat = generate_profile_groove(family, key, num_teeth, clearance_mm, print_extra_mm, backlash_mm)
        return wrap_groove_to_pulley(_build_groove_points(flat.primitives[1:-1], family),
                                     spec, num_teeth, print_extra_mm)
    r_od = spec['pitch'] * num_teeth / (2.0 * math.pi) - spec['pitch_line_diff']
    if clearance_mm is None:
        clearance_mm = spec['clearances']['STANDARD']
    limit = math.pi / num_teeth - LAND_MIN_MM / (2.0 * r_od)

    def build(half_backlash):
        pieces, tip_r = _right_half(key, spec, num_teeth, r_od, clearance_mm, half_backlash)
        return _with_tip(pieces, tip_r, r_od, print_extra_mm)

    half = backlash_mm / 2.0
    right = build(half)
    if half > 0 and _angle(right[-1]) > limit:       # Loose widens only as far as the land allows
        lo, hi = 0.0, half
        for _ in range(40):
            mid = (lo + hi) / 2.0
            lo, hi = (lo, mid) if _angle(build(mid)[-1]) > limit else (mid, hi)
        right = build(lo)
    left = [(-x, y) for x, y in reversed(right)]
    points = _filter_min_spacing(left + (right[1:] if right[0][0] < 1e-9 else right), 0.002)
    return points, r_od - print_extra_mm, _angle(right[-1])


def _angle(p):
    return math.atan2(p[0], p[1])


# A piece is (curve, steps): curve(t) for t in 0..1 gives (x, y, nx, ny), a point of the groove's
# right half and the unit normal into the material; steps is how many parts a file gets.

def _line(p, q, steps=1):
    length = math.hypot(q[0] - p[0], q[1] - p[1])
    nx, ny = (q[1] - p[1]) / length, -(q[0] - p[0]) / length
    return (lambda t: (p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1]), nx, ny)), steps


def _arc(cx, cy, r, a0, a1, steps, dome=False):
    """An arc round (cx, cy); a dome bulges into the groove, so its material is inside it."""
    side = -1.0 if dome else 1.0

    def curve(t):
        a = a0 + t * (a1 - a0)
        c, s = math.cos(a), math.sin(a)
        return cx + r * c, cy + r * s, side * c, side * s
    return curve, steps


def _right_half(key, spec, n, r_od, clearance, bs):
    """The pieces from the floor's middle up the right flank, past the outside radius, and the tooth
    tip's radius. bs is half the backlash: it moves the flank out (in: Tight), the floor with it."""
    if 'land_width' in spec:                                       # imperial: ISO 5294 Table 2
        phi = math.radians(spec['tooth_angle_deg'] / 2.0)
        depth = max(1e-4, spec['tooth_ht'] + clearance)
        corner = (spec['pitch'] - spec['land_width']) / 2.0 - depth * math.tan(phi)
        root = spec.get('root_radius', 0.0)
        return _floor_corner_flank(corner - root * math.tan((math.pi / 2 - phi) / 2.0), root, phi,
                                   r_od - depth, r_od, bs, 8), spec.get('tip_radius', 0.0)
    if 'Bg' in spec:                                               # STD: ISO 13050 Table 32
        return _std(spec, n, r_od, clearance, bs), spec['R2']
    row = next((r for r in spec['ranges'] if r['min'] <= n <= r['max']), None)
    if row is None:                                                # fewer teeth than the table's first row
        row = spec['ranges'][0]
    if 'GH' in row:                                                # RPP: ISO 13050 Table 23
        return _rpp(row, r_od, clearance, bs), row['rt']
    return _floor_corner_flank(row['X'], row['R1'], math.radians(row['phi']),        # HTD: Table 14; GT 5M
                               r_od - row['Hg'] - clearance, r_od, bs, 15), row['R2']


def _floor_corner_flank(flat, r, phi, floor_y, r_od, bs, steps):
    """A flat floor, an arc of radius r and a straight flank phi from the centre line."""
    flat = max(1e-4, flat + bs)
    x, y = flat + r * math.cos(phi), floor_y + r * (1.0 - math.sin(phi))
    up = 2.0 * (r_od - floor_y) + r
    return [_line((0.0, floor_y), (flat, floor_y)),
            _arc(flat, floor_y + r, r, -math.pi / 2, -phi, steps),
            _line((x, y), (x + up * math.tan(phi), y + up))]


def _rpp(row, r_od, clearance, bs):
    """A flat floor to XA and the parabola y' = K x'^2 from there, its axis turned by YB over XB.
    (Figure 17 domes the floor by RD, at most 0.04 mm between the belt tooth's two lobes: left out.)"""
    x0, y0, k = max(1e-4, row['XA'] + bs), r_od - row['GH'] - clearance, row['K']
    turn = math.atan2(row['YB'], row['XB'])
    c, s = math.cos(turn), math.sin(turn)
    top = math.sqrt(2.0 * (row['GH'] + clearance) / k)

    def curve(t):
        x = top * t
        tx, ty = c - 2 * k * x * s, s + 2 * k * x * c
        length = math.hypot(tx, ty)
        return x0 + x * c - k * x * x * s, y0 + x * s + k * x * x * c, ty / length, -tx / length
    return [_line((0.0, y0), (x0, y0)), (curve, 20)]


def _std(spec, n, r_od, clearance, bs):
    """Table 32: the right flank is an arc round a point of the pitch circle left of the centre line,
    Bg / 2 along that circle; the floor a dome of radius R5, R4 joining the two."""
    r1, r4, r5 = spec['R1'], spec['R4'], spec['R5']
    r_pitch = r_od + spec['pitch_line_diff']
    a = spec['Bg'] / 2.0 / r_pitch
    cx, cy = -(r_pitch * math.sin(a)) + bs, r_pitch * math.cos(a)
    dome_y = r_od - spec['tooth_ht'] - clearance - r5
    # R4's centre: r1 - r4 from the flank's, r4 + r5 from the dome's, on the right
    dx, dy = -cx, dome_y - cy
    d = math.hypot(dx, dy)
    h = ((r1 - r4) ** 2 - (r4 + r5) ** 2 + d * d) / (2.0 * d)
    w = math.sqrt(max(0.0, (r1 - r4) ** 2 - h * h))
    x4, y4 = cx + (h * dx - w * dy) / d, cy + (h * dy + w * dx) / d
    flank0 = math.atan2(y4 - cy, x4 - cx)
    floor1 = math.atan2(y4 - dome_y, x4)
    return [_arc(0.0, dome_y, r5, math.pi / 2, floor1, 8, dome=True),
            _arc(x4, y4, r4, floor1 - math.pi, flank0, 15),
            _arc(cx, cy, r1, flank0, 0.0, 15)]


def _with_tip(pieces, tip_r, r_od, pe):
    """The right half's points: the pieces up to the tooth tip's arc, and that arc on to the outside
    radius. The arc's centre is tip_r from the flank and from the outside circle; compensation keeps
    that centre and takes pe off the radius, down to a sharp tip."""
    r = max(tip_r, pe)

    def beyond(piece, t):                       # the arc's centre, were it to start here, is too far out
        x, y, nx, ny = piece(t)
        return math.hypot(x + r * nx, y + r * ny) > r_od - r

    last = len(pieces) - 1
    while last > 0 and beyond(pieces[last][0], 0.0):
        last -= 1
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2.0
        lo, hi = (lo, mid) if beyond(pieces[last][0], mid) else (mid, hi)

    points = []
    for i, (curve, steps) in enumerate(pieces[:last + 1]):
        end = lo if i == last else 1.0
        for k in range(0 if not points else 1, steps + 1):
            x, y, nx, ny = curve(end * k / steps)
            points.append((x + pe * nx, y + pe * ny))
    x, y, nx, ny = pieces[last][0](lo)
    cx, cy = x + r * nx, y + r * ny
    a0, a1 = math.atan2(-ny, -nx), math.atan2(cy, cx)
    if r - pe > 1e-6:
        points += [(cx + (r - pe) * math.cos(a0 + (a1 - a0) * k / 8), cy + (r - pe) * math.sin(a0 + (a1 - a0) * k / 8))
                   for k in range(1, 9)]
    return points

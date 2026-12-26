"""
test_support_rib_gap.py: the print-support ribs under a top flange printed in place stand the Air Gap
below it all along (the owner, 2026-12-25). From 2026-10-08, when their tips moved 1 mm out from the
teeth, the gap was wider at the inner end: 0.47 mm for 0.2 at a 15 degree flange.
"""
import math

import pytest

from exporters import flange_exporter as fx

FP = dict(supports_enabled=True, flange_3dprint=True, top_separate=False, flange_height_mm=1.5,
          support_nozzle_dia=0.4, support_max_spacing=10.0)


@pytest.mark.parametrize('angle', [8.0, 15.0, 25.0])
@pytest.mark.parametrize('rim', [1.0, 3.0, 6.0])         # 1.0: the rib's tip is held back by the rim
@pytest.mark.parametrize('gap,extra', [(0.2, 0.0), (0.0, 0.0), (0.35, 0.2)])
def test_the_gap_is_even(angle, rim, gap, extra):
    fp = dict(FP, flange_angle_deg=angle, rim_radius_mm=rim, support_air_gap=gap)
    rib = fx.build_support_ribs(fp, 'HTD', '5M', 20, 8.0, 10.0, print_extra_mm=extra)[1]
    r_od = fx._pulley_radii('HTD', '5M', 20, 0.0, extra)[0]
    flange = lambda r: 10.0 + max(0.0, r - r_od) * math.tan(math.radians(angle))   # its underside
    tip, outer = (math.hypot(*rib.vertices[i:i + 2, :2].mean(axis=0)) for i in (0, 2))   # its top's two ends
    assert r_od < tip < outer
    assert [round(flange(r) - z, 6) for r, z in ((tip, rib.vertices[0][2]), (outer, rib.vertices[2][2]))] == [gap, gap]


def _heights(tri, x, y):
    """Where the vertical line at (x, y) meets the triangles."""
    a, u, v = tri[:, 0], tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    a, u, v, det = (k[abs(det) > 1e-9] for k in (a, u, v, det))                   # upright ones aside
    dx, dy = x - a[:, 0], y - a[:, 1]
    s, t = (dx * v[:, 1] - dy * v[:, 0]) / det, (u[:, 0] * dy - u[:, 1] * dx) / det
    return (a[:, 2] + s * u[:, 2] + t * v[:, 2])[(s >= 0) & (t >= 0) & (s + t <= 1)]


def test_the_gap_in_the_stl(client):
    """The same in the file itself, measured under the flange it holds up."""
    from fuzz_pulley import _load_stl
    q = dict(family='HTD', pitch='5M', teeth='20', bore='8', belt_height='10', flange_enabled='1', flange_3dprint='1',
             flange_top_separate='0', flange_supports_enabled='1', flange_rim_radius='3', flange_height='1.5', flange_angle='15')
    r = client.get('/download/flange-assembly', query_string=q)
    assert r.status_code == 200
    m = _load_stl(r.data)
    r_od = fx._pulley_radii('HTD', '5M', 20, 0.0, 0.0)[0]
    n = max(4, math.ceil(math.ceil(2 * math.pi * (r_od + 3) / 10.0) / 4) * 4)
    t = math.pi / n                                                                # the first rib
    got = []
    for d in (1.1, 1.5, 2.0, 2.5, 2.9):
        x, y = (r_od + d) * math.cos(t), (r_od + d) * math.sin(t)
        z = sorted({round(float(h), 3) for h in _heights(m.triangles, x, y)})
        got.append(round(z[-2] - z[-3], 2))                                        # flange top, underside, rib
    assert max(got) - min(got) <= 0.01 and 0.2 <= min(got) <= 0.23                    # its facets rise a little

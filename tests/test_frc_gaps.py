"""FRC gaps 3 and 5 (the owner's "gaps recs", 2026-12-02).

Gap 3: the agents' clearance_height, left out, follows the belt standard's minimum face width,
as the page's does for a new design. Before, a face exactly the belt's width warned on every
9 and 15 mm HTD pulley (ISO 13050: 11 / 17 mm flanged, 15 / 21 mm unflanged). A value sent is
kept and still checked.

Gap 5: 3D Print Compensation grows every bore in the STL (round, D-flat, keyway) and the hub's
set-screw hole, as it already grew a spline's or hex bar's. SVG, DXF and STEP stay nominal."""
import io
import math
from urllib.parse import parse_qs, urlsplit

import numpy as np
import pytest
import trimesh
from shapely.geometry import Point, Polygon

HTD = dict(family="HTD", pitch="5M", teeth=18, bore=8)


def _check(client, **params):
    return client.post('/api/v1/check', json={"params": params})


def _face_warnings(d):
    return [w for w in d.get('warnings') or [] if 'pulley face is' in str(w)]


def _face(d, n=0):
    p = d['pulleys'][n]
    return p.get('face_width', p.get('belt_width', 0) + 0)


# ── gap 3: the face width ────────────────────────────────────────────────────

@pytest.mark.parametrize('belt, flanged, face', [(9, True, 11), (15, True, 17), (9, False, 15), (15, False, 21)])
def test_left_out_the_face_is_the_standards(client, belt, flanged, face):
    d = _check(client, **HTD, belt_height=belt, flange_enabled=flanged).get_json()
    assert _face_warnings(d) == [], d.get('warnings')
    assert d['pulleys'][0]['face_width_min'] == pytest.approx(face)
    assert not (d.get('fix') or {}).get('set', {}).get('clearance_height')


def test_a_drive_takes_the_widest_need(client):
    """Pulley 1 flanged needs +2, pulley 2 unflanged +6: the shared extra is 6."""
    d = _check(client, **HTD, belt_height=9, flange_enabled=True, dual=True, p2_teeth=36,
               p2_flange_enabled=False, belt_teeth=70).get_json()
    assert _face_warnings(d) == [], d.get('warnings')


@pytest.mark.parametrize('extra', [0, 1])
def test_a_value_sent_is_kept_and_checked(client, extra):
    d = _check(client, **HTD, belt_height=9, flange_enabled=True, clearance_height=extra).get_json()
    assert len(_face_warnings(d)) == 1
    assert d['fix']['set']['clearance_height'] == 2.0


def test_the_files_carry_the_face(client):
    d = client.post('/api/v1/files', json={"params": dict(HTD, belt_height=9, flange_enabled=True),
                                           "parts": ["pulley1"], "formats": ["stl"]}).get_json()
    url = d['files'][0]['url']
    assert parse_qs(urlsplit(url).query)['clearance_height'] == ['2']
    sent = client.post('/api/v1/files', json={"params": dict(HTD, belt_height=9, clearance_height=0.5),
                                              "parts": ["pulley1"], "formats": ["stl"]}).get_json()
    assert parse_qs(urlsplit(sent['files'][0]['url']).query)['clearance_height'] == ['0.5']


def test_a_profile_without_a_figure_takes_a_twentieth(client):
    """No published face width (GT2 has a Gates allowance, so take a family without): belt/20."""
    import agent
    from geometry import belt_specs as bs
    from app import PULLEY_SPECS, _resolve_key
    for fam, pitch in (("T", "T5"), ("AT", "AT5"), ("STD", "S5M")):
        key = _resolve_key(fam, pitch)
        if key in PULLEY_SPECS and bs.min_face_width(key, 10, True) is None:
            q = agent._face_width({"family": fam, "pitch": pitch, "belt_height": "10"})
            assert q["clearance_height"] == "0.5"
            return
    pytest.skip("every profile has a published face width")


def test_describe_says_so(client):
    d = client.get('/api/v1/describe').get_json()
    p = {x['name']: x for x in d['params']}
    assert 'default' not in p['clearance_height']
    assert 'Left out, it is what the belt standard asks for' in p['clearance_height']['help']
    assert 'every bore (round, D-flat, keyway, spline or hex)' in p['print_extra']['help']


# ── gap 5: the bore in the STL ───────────────────────────────────────────────

def _load(data):
    n = int(np.frombuffer(data[80:84], '<u4')[0])
    rec = np.dtype([('n', '<f4', 3), ('v', '<f4', (3, 3)), ('a', '<u2')])
    t = np.frombuffer(data[84:84 + 50 * n], rec)
    return trimesh.Trimesh(vertices=t['v'].reshape(-1, 3), faces=np.arange(3 * n).reshape(-1, 3),
                           process=True)


def _hole_at(mesh, z):
    from test_hub_setscrew import _material_at
    holes = [Polygon(i) for i in _material_at(mesh, z).interiors]
    return max(holes, key=lambda h: h.area)


STL_BASE = {'family': 'HTD', 'pitch': '5M', 'teeth': '40', 'belt_height': '10', 'clearance_height': '1',
            'clearance_preset': 'STANDARD', 'backlash_preset': 'STANDARD', 'bore': '8'}
BORES = {'round': {}, 'D-flat': {'hub_flat_depth': '1'}, 'keyway': {'hub_keyway_w': '3', 'hub_keyway_h': '1.4'}}


@pytest.mark.parametrize('shape', list(BORES))
def test_the_stl_bore_grows_by_the_compensation(client, shape):
    holes = {}
    for pe in ('0', '0.3'):
        r = client.get('/download/stl', query_string={**STL_BASE, **BORES[shape], 'print_extra': pe})
        assert r.status_code == 200, r.data[:200]
        holes[pe] = _hole_at(_load(r.data), 5.5)
    nominal, grown = holes['0'], holes['0.3']
    assert grown.contains(nominal.buffer(0.25, join_style=2))
    assert not grown.contains(nominal.buffer(0.35, join_style=2))
    assert grown.area - nominal.area == pytest.approx(nominal.length * 0.3, rel=0.12)


def test_the_bore_builder_grows_only_the_printed_hole():
    from exporters.step_exporter import _build_bore_2d
    for kw in ({}, {'flat_depth_mm': 1.0}, {'keyway_w_mm': 3.0, 'keyway_h_mm': 1.4}):
        nominal = _build_bore_2d(8.0, **kw)
        assert _build_bore_2d(8.0, print_mm=0.3, **kw).equals(nominal)          # SVG, DXF, PNG
        assert _build_bore_2d(8.0, printed=True, print_mm=0.0, **kw).equals(nominal)
        grown = _build_bore_2d(8.0, printed=True, print_mm=0.3, **kw)
        assert grown.area == pytest.approx(nominal.buffer(0.3, join_style=2, mitre_limit=4.0).area, rel=1e-6)


@pytest.mark.parametrize('hole', [{"shape": "circle", "diameter": 3.4}, {"shape": "hex", "flats": 5.5}])
def test_the_set_screw_hole_grows(hole):
    from types import SimpleNamespace
    from exporters.step_exporter import _screw_hole_cutter
    screw = SimpleNamespace(hole=hole)
    a = _screw_hole_cutter(3.0, 10.0, screw)
    b = _screw_hole_cutter(3.0, 10.0, screw, print_mm=0.2)
    wa, wb = (m.bounds[1][1] - m.bounds[0][1] for m in (a, b))
    assert wb - wa == pytest.approx(0.4, abs=0.02)
    assert _screw_hole_cutter(3.0, 10.0, screw, print_mm=0.0).volume == pytest.approx(a.volume)


def test_a_flange_takes_the_grown_bore():
    """The flanges' hole is the pulley's (flange_exporter cuts it with _build_bore_2d)."""
    import exporters.step_exporter as se
    from exporters import flange_exporter as fx
    seen, orig = [], se._build_bore_2d

    def spy(*a, **k):
        seen.append(k.get('print_mm'))
        return orig(*a, **k)
    se._build_bore_2d = spy
    try:
        fx.generate_3dprint_flange_stl('HTD', '5M', 40, 8.0, 10.0, print_extra_mm=0.3, which='both')
    finally:
        se._build_bore_2d = orig
    assert seen and all(v == 0.3 for v in seen), seen

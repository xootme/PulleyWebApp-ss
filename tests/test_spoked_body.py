"""A spoked pulley's STL and 3D view are joined as outlines, not as three solids lying on each other (the
owner's "triangles yes", 2026-12-24): the same shape within 0.002 mm, closed, with far less work."""
import io
import struct

import pytest
import trimesh
from shapely.geometry import Point, Polygon
from shapely.ops import linemerge, unary_union

import app as A
from exporters import step_exporter as E

ONE = {'family': 'HTD', 'pitch': '5M', 'teeth': '60', 'bore': '8', 'belt_height': '10', 'hub_od': '24', 'hub_height': '8',
       'spokes_enabled': '1', 'spokes_count': '5', 'spokes_width': '6', 'spokes_rim_depth': '6', 'spokes_hub_od': '24'}
THIN = {**ONE, 'spokes_height': '5'}
HEX = {**THIN, 'bore_shape': 'spline', 'spline_type': 'hex', 'spline_af': '12.7',
       'spokes_fillet_tip': '2', 'spokes_fillet_base': '2'}
SIX = {**ONE, 'spokes_count': '6', 'spokes_width': '5', 'spokes_rim_depth': '5'}   # the hub's join leaves corners that nearly meet
DESIGNS = {'full height': ONE, 'six narrow': SIX, 'thin': THIN, 'hex bore, fillets': HEX}


def _three_solids(outer, r_hub, r_rim, n, width, tip, base, height, web_h, bore_2d=None, hub_quarter=64):
    """The outlines at half height and at the bottom, from the three parts as they always were."""
    from exporters.png_exporter import _spoke_void_polygons
    voids = [E.ShapelyPolygon(v).simplify(0.05).buffer(0) for v in
             _spoke_void_polygons(r_hub, r_rim, n, width, fillet_tip_mm=tip, fillet_base_mm=base) if len(v) > 2]
    hub, rim = Point(0, 0).buffer(r_hub, hub_quarter), outer.difference(Point(0, 0).buffer(r_rim, 64))
    ends, middle = unary_union([hub, rim]), unary_union([hub, rim, outer.difference(unary_union(voids))])
    return [g.difference(bore_2d) if bore_2d is not None else g for g in (ends, middle)]


@pytest.fixture
def built(monkeypatch):
    """Every spoked body a request makes, with what it was made from."""
    got, real = [], E._spoked_body
    monkeypatch.setattr(E, '_spoked_body', lambda *a, **k: got.append((a, k, real(*a, **k))) or got[-1][2])
    A.app.config['TESTING'] = True
    return got


def _outline(mesh, z):
    """The mesh cut at `z`: its closed rings, one inside another, holes left out."""
    cut = trimesh.intersections.mesh_plane(mesh, [0, 0, 1], [0, 0, z])[:, :, :2].round(6)
    lines = linemerge([seg.tolist() for seg in cut if (seg[0] != seg[1]).any()])
    rings = list(lines.geoms) if hasattr(lines, 'geoms') else [lines]
    assert rings and all(r.is_ring for r in rings), 'the cut is not closed'
    flat = Polygon()
    for r in rings:
        flat = flat.symmetric_difference(Polygon(r))
    return flat


@pytest.mark.parametrize('path', ['/download/stl', '/api/preview-stl'])
@pytest.mark.parametrize('name', DESIGNS)
def test_the_shape_is_the_same(built, path, name):
    r = A.app.test_client().get(path, query_string=DESIGNS[name])
    assert r.status_code == 200, r.data[:300]
    assert len(built) == 1
    a, k, body = built[0]
    height, web_h = a[7], a[8]
    assert body.is_volume and body.bounds[:, 2] == pytest.approx([0, height], abs=1e-6)
    ends, middle = _three_solids(*a, **k)
    levels = [(height / 2, middle)] + ([(0.25 * (height - web_h), ends), (height - 0.25 * (height - web_h), ends)]
                                       if web_h < height else [])
    for z, want in levels:
        got = _outline(body, z)
        assert got.boundary.hausdorff_distance(want.boundary) < 0.002, (z, name)
        assert got.area == pytest.approx(want.area, rel=1e-6)
    lift = (height - web_h) / 2
    want = middle.area * web_h + ends.area * 2 * lift                    # and nothing between those levels
    assert body.volume == pytest.approx(want, rel=1e-5)


@pytest.mark.parametrize('path', ['/download/stl', '/api/preview-stl'])
def test_the_file_is_closed(path):
    A.app.config['TESTING'] = True
    for q in DESIGNS.values():
        data = A.app.test_client().get(path, query_string=q).data
        data = data[:84 + 50 * struct.unpack('<I', data[80:84])[0]]         # the design's own data follows the triangles
        mesh = trimesh.load(io.BytesIO(data), file_type='stl')
        assert mesh.is_watertight and mesh.volume > 0


def _counted(monkeypatch):
    sizes, real = [], trimesh.boolean.union
    monkeypatch.setattr(trimesh.boolean, 'union', lambda m, *a, **k: sizes.append([len(x.faces) for x in m]) or real(m, *a, **k))
    return sizes


def _body(web_h):
    outer = E.ShapelyPolygon(E._build_outline_points('HTD', '5M', 60, 0, 0, 0)[0]).buffer(0)
    return E._spoked_body(outer, 12.0, 38.0, 5, 6.0, 0.0, 0.0, 10.0, web_h)


def test_full_height_spokes_join_no_solids(monkeypatch):
    sizes = _counted(monkeypatch)
    assert _body(10.0).is_volume and not sizes


def test_thin_spokes_bring_no_teeth(monkeypatch):
    """The teeth are the rim's: a second copy of them on the spokes' solid was most of the work."""
    sizes = _counted(monkeypatch)
    assert _body(5.0).is_volume
    [(hub, rim, web)] = sizes
    assert web < rim / 2

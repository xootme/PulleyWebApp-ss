"""
test_finished_groove.py — grooves drawn on the finished pulley (geometry/finished_groove.py).

ISO 5294 Table 2 and ISO 13050 Tables 14, 23 and 32 dimension the finished groove. It used to be drawn on
a flat strip and bent round the pulley, which made it too narrow (HTD 5M 12T by 0.45 mm half-way down).
Checked against tests/standard_grooves.py, which shares no code with the app.
"""
import math

import pytest
from shapely.geometry import LineString, Point, Polygon

import standard_grooves as standard
from exporters import png_exporter, step_exporter, svg_exporter
from exporters.step_exporter import _build_outline_points
from geometry import finished_groove
from geometry.finished_groove import STRAIGHT, groove_on_pulley
from geometry.print_comp import cap
from geometry.pulley_geometry import (
    G_BELT_SPECS, PROFILE_KEY_PREFIX, PROFILE_PITCHES, PULLEY_SPECS, _build_groove_points,
    generate_profile_groove, pulley_outline_segments, wrap_groove_to_pulley,
)

TABLES = {'Imperial': standard.I, 'HTD': standard.H, 'RPP': standard.RP, 'STD': standard.S}
PITCHES = [(f, p, PROFILE_KEY_PREFIX.get(f, '') + p) for f, ps in PROFILE_PITCHES.items() for p in ps]
STRAIGHT_PITCHES = [q for q in PITCHES if q[2] in STRAIGHT]
SIZES = [(f, p, n) for f, ps in TABLES.items() for p in ps for n in (8, 10, 12, 20, 22, 28, 34, 40, 72)
         if n >= PULLEY_SPECS[PROFILE_KEY_PREFIX.get(f, '') + p]['min_teeth'] and standard.direct(f, p, n)]


def _groove(family, pitch, n, cl=0.0, pe=0.0, bl=0.0):
    return groove_on_pulley(family, PROFILE_KEY_PREFIX.get(family, '') + pitch, n, cl, pe, bl)


def test_every_table_of_the_standards_is_covered():
    assert {(f, p) for f, p, _ in SIZES} == {(f, p) for f, ps in TABLES.items() for p in ps}
    assert {k for _, _, k in STRAIGHT_PITCHES} == STRAIGHT


@pytest.mark.parametrize('family,pitch,n', SIZES)
def test_the_groove_is_the_standards(family, pitch, n):
    points, r_od, _ = _groove(family, pitch, n)
    ring, table_r = standard.direct(family, pitch, n)
    assert r_od == pytest.approx(table_r, abs=0.002)
    near = 0.004 + 0.0006 * PULLEY_SPECS[PROFILE_KEY_PREFIX.get(family, '') + pitch]['pitch']  # chords of the arcs
    line, edge = LineString(points), ring.exterior
    inside = lambda p: math.hypot(*p) < r_od - 0.005            # the reference rounds off the last hair's breadth
    assert max(edge.distance(Point(p)) for p in points if inside(p)) < near
    assert max(line.distance(Point(p)) for p in edge.segmentize(pitch_step(family, pitch)).coords if inside(p)) < near


def pitch_step(family, pitch):
    return PULLEY_SPECS[PROFILE_KEY_PREFIX.get(family, '') + pitch]['pitch'] / 60.0


def _width(points, y):
    xs = [x0 + (x1 - x0) * (y - y0) / (y1 - y0) for (x0, y0), (x1, y1) in zip(points, points[1:]) if (y0 > y) != (y1 > y)]
    return min(x for x in xs if x > 0) - max(x for x in xs if x < 0)


@pytest.mark.parametrize('pitch,n', [('XL', 10), ('L', 10), ('H', 14), ('XH', 18), ('XXH', 18)])
def test_a_download_has_table_2s_floor_width_and_angle(pitch, n, client):
    """Read off the DXF a customer gets: XL 10T was 1.01 mm and 29.4 degrees; Table 2 says 1.32 and 25."""
    import io
    import ezdxf
    p, a, bw, hg, phi, *_ = standard.I[pitch]
    r_od = p * n / 2 / math.pi - a
    data = client.get('/download/dxf', query_string=dict(family='Imperial', pitch=pitch, teeth=n, bore=5,
                      print_extra=0, clearance_preset='STANDARD', backlash_preset='STANDARD')).data
    grooves = [[(q[0], q[1]) for q in e.fit_points] for e in ezdxf.read(io.StringIO(data.decode())).modelspace()
               if e.dxf.layer == 'PROFILE' and e.dxftype() == 'SPLINE']
    top = max(grooves, key=lambda g: sum(y for _, y in g) / len(g))
    hi, lo = _width(top, r_od - 0.50 * hg), _width(top, r_od - 0.62 * hg)
    slope = (hi - lo) / (0.12 * hg)
    assert math.degrees(math.atan(slope / 2)) == pytest.approx(phi, abs=0.1)
    assert lo - slope * 0.38 * hg == pytest.approx(bw, abs=0.005)


def test_every_file_and_view_draws_this_groove(monkeypatch):
    """The 2D previews, the STL and the DXF and STEP outline all ask groove_on_pulley."""
    class Asked(Exception):
        pass

    def ask(*_):
        raise Asked
    for module in (finished_groove, png_exporter, step_exporter, svg_exporter):
        monkeypatch.setattr(module, 'groove_on_pulley', ask)
    for draw in (lambda: pulley_outline_segments('HTD', '5M', 20), lambda: _build_outline_points('HTD', '5M', 20),
                 lambda: svg_exporter.generate_svg('HTD', '5M', 20, 8.0)):
        with pytest.raises(Asked):
            draw()
    for module in (png_exporter, svg_exporter, step_exporter):
        assert not hasattr(module, 'wrap_groove_to_pulley')


@pytest.mark.parametrize('family,pitch,key', STRAIGHT_PITCHES)
def test_every_fit_and_compensation_is_a_sound_outline(family, pitch, key):
    """Each preset, with and without the most compensation: no crossing, and the outside diameter is never
    used up between two grooves (Loose at few teeth would have)."""
    spec = PULLEY_SPECS[key]
    for n in {spec['min_teeth'], spec['min_teeth'] + 1, 40, 150}:
        for fit in ('TIGHT', 'STANDARD', 'LOOSE'):
            for pe in (0.0, cap(family, pitch, n)):
                cl, bl = spec['clearances'][fit], spec['backlash'][fit]
                _, r_od, edge = _groove(family, pitch, n, cl, pe, bl)
                assert edge < math.pi / n, (n, fit, pe)
                assert Polygon(_build_outline_points(family, pitch, n, cl, bl, pe)[0]).is_valid, (n, fit, pe)


@pytest.mark.parametrize('family,pitch,n', [('Imperial', 'L', 20), ('Imperial', 'MXL', 12), ('HTD', '5M', 12),
                                            ('HTD', '5M', 40), ('RPP', '8M', 30), ('STD', '8M', 24)])
def test_compensation_moves_every_surface_the_full_value(family, pitch, n):
    """0.2 mm is more than MXL's tip radius (0.13): there the tip comes out sharp and moves further."""
    pe = 0.2
    nominal, r0, _ = _groove(family, pitch, n)
    points, r1, _ = _groove(family, pitch, n, pe=pe)
    assert r0 - r1 == pytest.approx(pe, abs=1e-9)
    assert math.hypot(*points[0]) == pytest.approx(r1, abs=1e-6) == math.hypot(*points[-1])
    line = LineString(nominal)
    moved = [line.distance(Point(p)) for p in points]
    assert min(moved) > pe - 0.003
    assert max(moved[len(moved) // 4:-(len(moved) // 4)]) < pe + 0.003          # below the tips


def test_backlash_moves_each_side_by_half():
    a, b = _groove('HTD', '5M', 20)[0], _groove('HTD', '5M', 20, bl=0.1)[0]
    y = _groove('HTD', '5M', 20)[1] - 1.0
    assert _width(b, y) - _width(a, y) == pytest.approx(0.1, abs=0.001)


def test_too_few_teeth_for_the_table_take_its_nearest_row():
    """HTD 8M 15T: Table 14 starts at 22 teeth. The row for 90 teeth and more was used."""
    row = PULLEY_SPECS['8M']['ranges'][0]
    points, r_od, _ = _groove('HTD', '8M', 15)
    assert r_od - min(y for _, y in points) == pytest.approx(row['Hg'], abs=1e-6)


def test_gt_5m_takes_its_belt_tooth():
    """Gates' 5 mm tooth is 1.93 mm; the groove was 1.778. The depth is kept twice: the bore, hub and spoke
    rules read tooth_ht, the groove Hg."""
    for pitch in ('2M', '3M', '5M'):
        spec = PULLEY_SPECS['GT' + pitch]
        assert {r['Hg'] for r in spec['ranges']} == {spec['tooth_ht']}, pitch
        assert spec['tooth_ht'] >= G_BELT_SPECS['G' + pitch]['ht'], pitch
    points, r_od, _ = _groove('GT', '5M', 40, cl=PULLEY_SPECS['GT5M']['clearances']['STANDARD'])
    assert r_od - min(math.hypot(*p) for p in points) == pytest.approx(1.95, abs=1e-6)


@pytest.mark.parametrize('n', [12, 20, 30])
def test_gt_5m_has_room_for_its_belt_tooth(n):
    """Rigid and centred, half-way down: bent, the groove was 0.59 mm too narrow for it at 12 teeth."""
    from geometry.pulley_geometry import _belt_tooth
    spec = PULLEY_SPECS['GT5M']
    points, r_od, _ = _groove('GT', '5M', n, cl=spec['clearances']['STANDARD'], bl=spec['backlash']['STANDARD'])
    belt, tooth = _belt_tooth('GT', '5M')
    free = _width(points, r_od - belt['ht'] / 2) - _width(tooth, -belt['ht'] / 2)
    assert 0.02 < free < 0.25


@pytest.mark.parametrize('pitch', ['2M', '3M', '5M'])
def test_the_small_std_sizes_are_drawn_as_the_standards_two(pitch):
    """Our own numbers, S8M's scaled: the flank is R1 round a point of the pitch circle, as Table 32's."""
    spec, n = PULLEY_SPECS['S' + pitch], 24
    points, r_od, _ = _groove('STD', pitch, n)
    r_pitch, a = r_od + spec['pitch_line_diff'], spec['Bg'] / 2 / (r_od + spec['pitch_line_diff'])
    cx, cy = -r_pitch * math.sin(a), r_pitch * math.cos(a)
    flank = [p for p in points if p[0] > 0 and 0.3 < (r_od - p[1]) / spec['tooth_ht'] < 0.7]
    assert flank and all(math.hypot(x - cx, y - cy) == pytest.approx(spec['R1'], abs=1e-6) for x, y in flank)
    middle = min(points, key=lambda p: abs(p[0]))                    # the floor is a dome: Hg is at its middle
    assert r_od - middle[1] == pytest.approx(spec['tooth_ht'], abs=0.001)


def test_the_rpp_belts_are_one_series():
    """ISO 13050 Table 18 prints R20M's C ten times too small; with it the tooth folded back on itself."""
    from geometry.pulley_geometry import R_BELT_SPECS, _build_r_belt_tooth
    for key, spec in R_BELT_SPECS.items():
        assert 8.5 < spec['C'] * spec['pitch'] < 9.5, key
        xs = [x for x, _ in _build_r_belt_tooth(spec)]
        assert all(b >= a - 1e-6 for a, b in zip(xs, xs[1:])), key


@pytest.mark.parametrize('family,pitch,key', [q for q in PITCHES if q[2] not in STRAIGHT])
def test_the_others_are_the_strip_as_before(family, pitch, key):
    flat = generate_profile_groove(family, key, 30, 0.01, 0.1, 0.02)
    assert groove_on_pulley(family, key, 30, 0.01, 0.1, 0.02) == wrap_groove_to_pulley(
        _build_groove_points(flat.primitives[1:-1], family), PULLEY_SPECS[key], 30, 0.1)

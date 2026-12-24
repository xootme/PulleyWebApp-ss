"""A drive's files and pictures are built at the spacing check gives (2026-12-23, "pulley file fix yes").

Each route took center_distance as it was sent, or the touching pitch circles when there was none, while
check settles it to a whole belt (from 100 mm when there is none): an agent's {"dual": true} was 100.0 mm
in check and 19.1 mm in the STEP. geometry.pulley_geometry.settle_centre is now the one place for both."""
import json
import re

import numpy as np
import pytest

import agent
import app as A
from exporters import assembly as asm
from geometry.pulley_geometry import settle_centre

BASE = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'p2_teeth': '60', 'bore': '8', 'p2_bore': '8',
        'belt_height': '10', 'dual': 'true', 'n_belt': '1'}
SENT = {'none sent': {}, 'not settled': {'center_distance': '150'}, 'too short': {'center_distance': '20'},
        'settled, as the page rounds it': {'center_distance': '151.65'}}
# route -> what builds its spacing: a function of app's (its centre and belt teeth, if it has them), or the STEP worker
ROUTES = {'/api/preview': 'generate_png_dual', '/api/preview-stl': 'generate_drive_stl_preview',
          '/download/belt-svg': 'generate_svg_dual', '/download/belt-dxf': 'generate_belt_dxf_dual',
          '/download/all-dxf': 'generate_combined_layout_dxf', '/download/belt-stl': '_build_belt_mesh',
          '/download/belt-step': None, '/download/all-step': None, '/download/assembly-step': None}
NTH = {'generate_drive_stl_preview': 6, '_build_belt_mesh': 4}       # the centre, given by place


class Built(Exception):
    """Stops a route once its centre is known."""


@pytest.fixture
def client():
    A.app.config['TESTING'] = True
    with A.app.test_client() as c:
        yield c


def _built(monkeypatch, client, path, query):
    """[(centre, belt teeth or None), ...] a request builds at: every place it uses one."""
    seen = []
    name = ROUTES[path]
    if name:
        def spy(*a, **k):
            seen.append((k['center_dist_mm'] if 'center_dist_mm' in k else a[NTH[name]], k.get('n_belt_teeth')))
            raise Built('seen')
        monkeypatch.setattr(A, name, spy)
    else:
        def worker(kw, *a, **k):
            belt = kw if kw['export_type'] == 'belt' else kw['belt_kw']
            seen.append((belt['center_dist_mm'], belt.get('n_belt_teeth')))
            if 'manifest' in kw:
                seen.append((kw['manifest']['parts'][1]['placement']['origin'][0], None))
            raise RuntimeError('seen')
        monkeypatch.setattr(A, '_run_ss_worker', worker)
    client.get(path, query_string=query)
    assert seen, f'{path} built nothing'
    return seen


def _agrees(seen, drive, where):
    for centre, teeth in seen:
        assert centre == pytest.approx(drive['centre'], abs=0.0051), where
        assert teeth in (None, drive['belt_teeth']), where


@pytest.mark.parametrize('sent', SENT)
@pytest.mark.parametrize('path', ROUTES)
def test_a_route_builds_at_checks_spacing(monkeypatch, client, path, sent):
    q = {**BASE, **SENT[sent]}
    _agrees(_built(monkeypatch, client, path, q), agent.check(q)['drive'], (path, sent))


@pytest.mark.parametrize('sent', SENT)
def test_the_all_parts_job_builds_at_checks_spacing(sent):
    q = {**BASE, **SENT[sent]}
    kw = A._belt_step_kw(q, A._step_kw_of(q, ''), A._step_kw_of(q, 'p2_'))
    _agrees([(kw['center_dist_mm'], kw['n_belt_teeth'])], agent.check(q)['drive'], sent)


def test_a_drive_of_defaults_only(monkeypatch, client):
    q = {'dual': 'true'}
    assert agent.check(q)['drive']['centre'] == pytest.approx(100.0)
    for path in ROUTES:
        with monkeypatch.context() as m:
            assert all(c == pytest.approx(100.0) for c, _ in _built(m, client, path, q)), path


@pytest.mark.parametrize('extra', [{}, {'center_distance': 150}, {'center_distance': 151.65}, {'belt_teeth': 100}])
def test_every_file_the_api_lists_is_at_checks_spacing(monkeypatch, client, extra):
    """End to end as an agent asks: check, files, then each drive file's own link."""
    params = {'dual': True, 'teeth': 20, 'p2_teeth': 60, 'bore': 8, 'p2_bore': 8, **extra}
    drive = client.post('/api/v1/check', json={'params': params}).get_json()['drive']
    if 'belt_teeth' in extra:
        assert drive['belt_teeth'] == 100
    listed = client.post('/api/v1/files', json={'params': params}).get_json()['files']
    paths = set()
    for f in listed:
        path, _, query = f['url'].partition('?')
        path = path[path.index('/download/'):]
        if path in ROUTES:
            paths.add(path)
            with monkeypatch.context() as m:
                _agrees(_built(m, client, path, query), drive, f['url'][:120])
    assert paths == {'/download/assembly-step', '/download/belt-stl', '/download/belt-svg', '/download/belt-dxf',
                     '/download/all-dxf'}


# ── measured in the files themselves ─────────────────────────────────────────

@pytest.mark.parametrize('sent', ['none sent', 'not settled'])
def test_the_belts_stl_measures_checks_spacing(client, sent):
    q = {**BASE, **SENT[sent]}
    data = client.get('/download/belt-stl', query_string=q).data
    n = int.from_bytes(data[80:84], 'little')
    x = np.frombuffer(data[84:84 + 50 * n], dtype=[('f', '<f4', 12), ('a', '<u2')])['f'][:, [3, 6, 9]]
    r1, r2 = (t * 5 / (2 * np.pi) for t in (20, 60))          # pulley 1 at x = 0, the belt's back as far past each
    assert float(x.max() + x.min()) + r1 - r2 == pytest.approx(agent.check(q)['drive']['centre'], abs=0.03)


@pytest.mark.skipif(not asm.can_assemble(asm.ss_binary()), reason='no small_step with assemble')
def test_the_assembly_step_measures_checks_spacing(client):
    r = client.get('/download/assembly-step', query_string=BASE)
    assert r.status_code == 200
    at = [float(v) for v in re.findall(rb"CARTESIAN_POINT\('[^']*',\(([-\d.E+]+),0\.?0*,0\.?0*\)\)", r.data)]
    centre = agent.check(BASE)['drive']['centre']
    assert any(abs(v - centre) < 1e-3 for v in at) and not any(abs(v - 63.662) < 0.01 for v in at)


# ── a settled centre is left alone ───────────────────────────────────────────

@pytest.mark.parametrize('pitch,t1,t2,c0', [(5.0, 20, 60, 150.0), (2.0, 16, 40, 80.0), (5.08, 10, 72, 300.0), (8.0, 22, 22, 1.0)])
def test_a_settled_centre_is_built_as_sent(pitch, t1, t2, c0):
    """The page sends its box, to 0.01 mm: its files stay the same to the byte."""
    n, centre, built = settle_centre(pitch, t1, t2, c0)
    assert built == centre
    for sent in (round(centre, 2), centre):
        again = settle_centre(pitch, t1, t2, sent)
        assert again[0] == n and again[2] == sent and again[1] == pytest.approx(centre, abs=1e-6)


# ── check's Auto-fix speaks the API's names ──────────────────────────────────

def test_a_fixs_set_is_accepted_by_the_api(client):
    """The gateway tells an agent to put an option's set into its params: {"flange1_enabled": true} was a 400."""
    drive = {'dual': True}
    asked = [drive, {**drive, 'teeth': 14, 'p2_teeth': 60, 'center_distance': 80},
             {'teeth': 20, 'hub_od': 14, 'hub_height': 8, 'hub_screw_size': 'M5', 'hub_screw_hold': 'nut', 'hub_screw_count': 1},
             {'teeth': 12, 'bore': 14}]
    for params in asked:
        fixes = client.post('/api/v1/check', json={'params': params}).get_json()['fixes']
        assert fixes, params
        for f in fixes:
            assert f['set'] == f['params'], f
            r = client.post('/api/v1/check', json={'params': {**params, **f['set']}})
            assert r.status_code == 200, (f['set'], r.get_data()[:300])


def test_every_field_a_fix_can_set_has_an_api_name(client):
    names = {p['name'] for p in client.get('/api/v1/describe').get_json()['params']}
    names |= {f'p2_{n}' for n in names}
    from pathlib import Path
    src = Path(A.__file__).read_text(encoding='utf-8')
    fields = set(re.findall(r"f'((?:hub|spline|flange|spokes|bore)\{n\}_\w+)'", src))
    assert len(fields) >= 15
    value = {'preset': '6,11,14,3', 'hex_preset': 'metric:8', 'retention': 'set_screw_std'}
    for field in fields:
        for n in '12':
            rest = field.split('_', 1)[1]
            got = agent._fix_params({field.replace('{n}', n): value.get(rest, 1)})
            assert got and set(got) <= names, (field, got)


def test_the_page_settles_a_typed_belt_before_the_download_window():
    """parity_ui drives it; this is its place in the page."""
    from pathlib import Path
    page = (Path(A.__file__).parent / 'templates' / 'index.html').read_text(encoding='utf-8').replace('\r\n', '\n')
    assert 'async function openDownloadWindow() {\n  closeDlMenus();\n  await settlePending();\n' in page

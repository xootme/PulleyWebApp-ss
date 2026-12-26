"""
test_made_at_the_limit.py: a design whose 3D Print Compensation the teeth took before ADR-026.

The straight grooves leave narrower pulley teeth, so the most compensation is less (HTD 5M 12T: 0.29 mm,
was 0.40). A design made and paid for between the two is still taken, its parts are made at the new limit,
and it is the same purchase: a second download costs nothing (the owner, 2026-12-25).
"""
import json
import re
from pathlib import Path

import pytest

from charging import charges
from cct_common.tokens import design_key
from geometry import print_comp
from test_charging import paid  # noqa: F401  (the fixture)

P = {'family': 'HTD', 'pitch': '5M', 'teeth': '12', 'bore': '5', 'belt_height': '10', 'print_extra': '0.4'}
AT = dict(P, print_extra='0.29')
LINE = '3D Print Compensation is made at 0.29 mm, the most these teeth take now. Your design still says 0.40 mm.'
DRIVE = dict(P, dual='true', p2_teeth='60', p2_bore='8', p2_print_extra='0.35', center_distance='120', n_belt='0')


def _get(paid, path, q, **extra):
    return paid.client.get(path, query_string={**q, **extra}, headers=paid.auth)


def test_the_limits_before():
    """BEFORE is version 2.0.53's cap, every belt whose groove changed; accepted() is never under the cap."""
    from geometry.finished_groove import STRAIGHT
    from geometry.pulley_geometry import PROFILE_KEY_PREFIX, PULLEY_SPECS
    assert {PROFILE_KEY_PREFIX.get(f, '') + p for f, p in print_comp.BEFORE} == STRAIGHT
    for (f, p), steps in print_comp.BEFORE.items():
        assert steps[0][0] == PULLEY_SPECS[PROFILE_KEY_PREFIX.get(f, '') + p]['min_teeth']
        assert [t for t, _ in steps] == sorted({t for t, _ in steps})
    assert [print_comp.accepted('HTD', '5M', n) for n in (12, 20)] == [0.40, 0.42]
    assert print_comp.accepted('GT', '2M', 10) == print_comp.cap('GT', '2M', 10) == 0.18


def test_what_it_took_before_is_not_refused(client):
    from geometry import labels
    labels.compensation(P)                                                       # 0.40: no Refused
    labels.compensation(DRIVE)
    with pytest.raises(ValueError):
        labels.compensation(dict(P, print_extra='0.41'))


def test_the_dimensions_panel_says_so(client):
    r = client.get('/api/dimensions', query_string=P)
    assert r.status_code == 200 and r.get_json()['warnings'][0] == LINE and r.get_json()['made'] == [LINE]
    at = client.get('/api/dimensions', query_string=AT).get_json()
    assert at['made'] == [] and LINE not in at['warnings']
    assert r.get_json()['pulleys'] == at['pulleys']                              # the sizes it is made with


def test_only_the_pulley_it_concerns(client):
    body = client.get('/api/dimensions', query_string=DRIVE).get_json()
    assert print_comp.cap('HTD', '5M', 60) >= 0.35 and body['made'] == [LINE]
    other = dict(DRIVE, teeth='60', p2_teeth='12', print_extra='0.35', p2_print_extra='0.4')
    assert client.get('/api/dimensions', query_string=other).get_json()['made'] == ['Pulley 2 ' + LINE]
    alone = {k: v for k, v in other.items() if k != 'dual'}                      # pulley 2 isn't there
    assert client.get('/api/dimensions', query_string=alone).get_json()['made'] == []


@pytest.mark.parametrize('path', ['/api/dimensions', '/download/stl', '/download/step', '/download/svg'])
def test_more_than_it_took_before_is_still_refused(client, path):
    r = client.get(path, query_string=dict(P, print_extra='0.41'))
    assert r.status_code == 400 and 'can be at most 0.29 mm' in r.get_json()['error'] and r.get_json()['fix'] == '0.29'


def test_a_preview_with_no_teeth_yet_is_still_a_picture(client):
    """Teeth half typed ("0"): the picture is of the belt's fewest, as before, with or without compensation."""
    for q in (dict(P, teeth='0'), dict(P, teeth='0', print_extra='0')):
        assert client.get('/api/preview', query_string=q).status_code == 200
    assert client.get('/api/preview', query_string=dict(P, teeth='0')).data == client.get('/api/preview', query_string=P).data


def _shape(data):
    from fuzz_pulley import _load_stl
    m = _load_stl(data)
    return round(m.volume, 3), [round(float(x), 4) for x in m.extents]


def test_the_stl_and_the_3d_view_are_made_at_the_limit(client):
    for path in ('/download/stl', '/api/preview-stl'):
        got, at, less = (_shape(client.get(path, query_string=q).data) for q in (P, AT, dict(P, print_extra='0.2')))
        assert got == at != less, path


def test_the_drawings_are_made_at_the_limit(client):
    paths = lambda q: re.findall(rb' d="([^"]+)"', client.get('/download/svg', query_string=q).data)     # noqa: E731
    assert paths(P) == paths(AT) != paths(dict(P, print_extra='0.2'))
    assert client.get('/api/preview', query_string=P).data == client.get('/api/preview', query_string=AT).data


@pytest.mark.parametrize('path', ['/download/step', '/download/all-step', '/download/flange-step',
                                  '/api/download/step-async', '/api/download/all-step-async'])
def test_every_step_is_made_at_the_limit(client, monkeypatch, path):
    """What small_step is handed: 0.29 for pulley 1, pulley 2's own 0.35, never the 0.4 it says."""
    import app as A
    monkeypatch.setenv('PULLEY_TESTING', '1')
    seen = []

    def worker(kw, *a, **k):
        seen.append(json.dumps(kw, default=str))
        raise RuntimeError('seen')
    monkeypatch.setattr(A, '_run_ss_worker', worker)
    q = dict(DRIVE, feature_build='1', flange_enabled='1', flange_3dprint='1')
    if path.startswith('/api/'):
        client.post(path, json=q)
    else:
        client.get(path, query_string=q)
    assert seen, path
    said = set(re.findall(r'"print_extra_mm\d?": ([\d.]+)', ' '.join(seen)))
    assert '0.29' in said and said <= {'0.29', '0.35', '0.0'}, said


def test_the_file_keeps_the_design_as_it_was(client):
    """Import opens the design with the 0.4 it was saved with, not the 0.29 it was made at."""
    from cct_common.stl import extract_stl
    meta = extract_stl(client.get('/download/stl', query_string=P).data)
    assert '"print_extra": "0.4"' in json.dumps(meta) and '0.29' not in json.dumps(meta)


# ── the same purchase ────────────────────────────────────────────────────────

def test_a_link_downloads_what_was_paid_for_again_free(paid):
    r = _get(paid, '/download/stl', P)
    assert r.status_code == 200 and r.headers['X-CCT-Tokens-Charged'] == '3'
    spend = [h for h in paid.tokens.history(paid.acct) if h['kind'] == 'spend'][0]
    assert spend['design_key'] == design_key(P)                                  # the key 2.0.53 charged it under
    for path in ('/download/stl', '/download/svg', '/download/dxf'):
        r = _get(paid, path, P)
        assert r.status_code == 200 and r.headers['X-CCT-Tokens-Charged'] == '0', path
    assert paid.balance() == 17


def test_the_saved_design_downloads_again_free(paid):
    """The page's way: a registered design, its files as links and as the window's zip."""
    did = charges.designs.register(paid.acct, DRIVE)
    q = dict(P, design_id=did)
    assert _get(paid, '/download/stl', q).headers['X-CCT-Tokens-Charged'] == '3'
    assert _get(paid, '/download/stl', q).headers['X-CCT-Tokens-Charged'] == '0'


def test_the_zip_is_free_again_and_made_at_the_limit(paid, monkeypatch):
    import io
    import zipfile
    monkeypatch.setenv('PULLEY_TESTING', '1')
    did = charges.designs.register(paid.acct, P)

    def zipped():
        r = paid.client.post('/api/download/bundle', headers=paid.auth, json={
            'design_id': did, 'name': 'x', 'files': [{'path': '/download/stl', 'params': P}]})
        assert r.status_code == 200, r.data[:300]
        s = paid.client.get(r.get_json()['status_url']).get_json()
        assert s['status'] == 'done', s
        z = zipfile.ZipFile(io.BytesIO(paid.client.get(s['output_file']).data))
        return z.read(next(n for n in z.namelist() if n.endswith('.stl')))
    first = zipped()
    assert paid.balance() == 17
    assert _shape(zipped()) == _shape(first) == _shape(paid.client.get('/download/stl', query_string=AT, headers=paid.auth).data)
    assert paid.balance() == 14                                                  # the 3 are AT's: a design of its own


def test_the_connector_says_so_and_downloads_again_free(paid):
    """/api/v1/check tells the agent; /api/v1/files' links cost nothing the second time."""
    params = {'family': 'HTD', 'pitch': '5M', 'teeth': 12, 'bore': 5, 'belt_height': 10, 'print_extra': 0.4}
    c = paid.client.post('/api/v1/check', json={'params': params}, headers=paid.auth)
    assert c.status_code == 200 and LINE in json.dumps(c.get_json(), ensure_ascii=False)

    def fetch():
        r = paid.client.post('/api/v1/files', json={'params': params, 'formats': ['stl']}, headers=paid.auth)
        assert r.status_code == 200, r.data[:300]
        urls = re.findall(r'"(?:https?://[^"/]+)?(/[^"]*download/[^"]+)"', r.get_data(as_text=True))
        assert urls, r.get_json()
        got = [paid.client.get(u.replace('\\u0026', '&'), headers=paid.auth) for u in urls]
        assert all(g.status_code == 200 for g in got)
        return sum(int(g.headers['X-CCT-Tokens-Charged']) for g in got)
    assert fetch() == 3 and fetch() == 0


def test_the_download_window_says_so():
    page = (Path(__file__).parent.parent / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert '_dimsMade = data.made || [];' in page and '..._dimsMade.map(inchMessage)]' in page

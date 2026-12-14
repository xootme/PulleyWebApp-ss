"""
test_agent.py — the agent interface (ADR-019): /api/v1/describe, check, files
and quote (agent.py on cct_common.agent_api), and cct_common's MCP gateway
driving them — through an HTTP adapter onto the Flask test client, so the
gateway's own code (downloads, filenames, token headers) runs unchanged.
"""
import asyncio

import pytest

from cct_common.mcp_gateway import Gateway, GatewayError

BASE = 'http://pulleys.test'
DRIVE = {"family": "HTD", "pitch": "5M", "teeth": 24, "belt_height": 10, "dual": True, "p2_teeth": 36,
         "center_distance": 120, "bore_shape": "spline", "spline_type": "straight", "spline_n": 6,
         "spline_minor": 23, "spline_major": 26, "spline_width": 6, "spline_ring_top": True,
         "spline_washer": True, "hub_od": 25, "hub_height": 10,
         "p2_bore_shape": "spline", "p2_spline_type": "hex", "p2_spline_af": 12.7, "p2_spline_series": "inch"}
ROUND = {"family": "GT", "pitch": "2M", "teeth": 20, "bore": 5, "belt_height": 6}


def flask_http(client, headers=None):
    """The gateway's http(method, url, body, headers) onto the test client."""
    def http(method, url, body=None, hdrs=None):
        assert url.startswith(BASE), url
        r = client.open(url[len(BASE):], method=method, json=body, headers={**(headers or {}), **(hdrs or {})})
        return r.status_code, dict(r.headers), r.data
    return http


@pytest.fixture
def gw(client, tmp_path):
    return Gateway({'pulleys': BASE}, http=flask_http(client), token_path=tmp_path / 'token')


# ── the four routes ─────────────────────────────────────────────────────────

def test_describe(client):
    d = client.get('/api/v1/describe').get_json()
    assert d['app'] == 'pulleys' and d['api_version'] == 1 and d['units'] == 'mm'
    names = {p['name'] for p in d['params']}
    for key in ('family', 'pitch', 'teeth', 'bore', 'belt_height', 'dual', 'center_distance', 'bore_shape',
                'spline_type', 'spline_af', 'spline_ring_top', 'hub_od', 'hub_screw_size', 'flange_enabled',
                'spokes_enabled', 'flange_supports_enabled', 'flange_nubs_enabled'):
        assert key in names, key
    pitch = next(p for p in d['params'] if p['name'] == 'pitch')
    assert pitch['choices_by']['family']['Imperial'] == ['MXL', 'XL', 'L', 'H', 'XH', 'XXH']
    assert next(p for p in d['params'] if p['name'] == 'teeth')['per_part'] is True
    assert 'p2_' in d['prefixes'] and {p['id'] for p in d['parts']} >= {'pulley1', 'pulley2', 'belt', 'shaft1'}


def test_bad_params_are_all_listed(client):
    r = client.post('/api/v1/check', json={"params": {"teeth": 5.5, "pitch": "7M", "colour": "red",
                                                      "dual": "maybe", "p2_family": "HTD"}})
    assert r.status_code == 400
    d = r.get_json()
    assert d['code'] == 'BAD_PARAMS' and len(d['details']) == 5
    text = ' '.join(d['details'])
    for words in ("unknown parameter 'colour'", "whole number", "3M, 5M", "true or false",
                  "unknown parameter 'p2_family'"):          # family isn't per pulley
        assert words in text, words


def test_check_and_its_autofix_as_parameters(client):
    """The page's Auto-fix, keyed by parameters an agent can send back."""
    d = client.post('/api/v1/check', json={"params": DRIVE}).get_json()
    assert d['drive']['belt_teeth'] == 79 and d['spline1']['label'] == '6 × 23 × 26 (B 6)'
    assert d['spline2']['label'] == 'hex 1/2" (12.7 mm AF)'
    fix = d['fix']['params']
    assert fix['hub_od'] == 30.5 and (fix['spline_n'], fix['spline_minor'], fix['spline_major']) == (6, 16, 20)
    again = client.post('/api/v1/check', json={"params": dict(DRIVE, **fix)}).get_json()
    assert again['fixes'] == [] and again['fix'] == {'set': {}, 'changes': [], 'params': {}}   # cct_common 0.58.0


def test_autofix_face_width_is_not_a_float_tenth_over(client):
    """An L drive: 14.3 mm minimum face for a 10 mm belt is 4.3 mm of extra
    face, as the page says, not the 4.4 that float rounding gave. The face sent as the belt's
    width alone: left out, it is already the standard's (FRC gap 3)."""
    d = client.post('/api/v1/check', json={"params": {"family": "Imperial", "pitch": "L", "teeth": 20,
                                                      "dual": True, "p2_teeth": 30,
                                                      "clearance_height": 0}}).get_json()
    assert d['pulleys'][0]['face_width_min'] == 14.3
    assert d['fix']['params']['clearance_height'] == 4.3


# ── belt_teeth: a belt's tooth count sets the centre (Sprocket's links; for the Drive Train Designer) ──

def _check(client, **params):
    return client.post('/api/v1/check', json={"params": params})


def test_describe_lists_belt_teeth(client):
    d = client.get('/api/v1/describe').get_json()
    p = next(p for p in d['params'] if p['name'] == 'belt_teeth')
    assert (p['type'], p['min'], p['max'], p['when'], p['group']) == ('integer', 10, 20000, {'dual': True}, 'Drive')


@pytest.mark.parametrize('family,pitch,t1,t2,n', [
    ('HTD', '5M', 24, 36, 79), ('HTD', '5M', 24, 36, 80), ('GT', '2M', 20, 20, 100),
    ('Imperial', 'MXL', 18, 60, 401), ('T', 'T10', 40, 15, 61), ('RPP', '3M', 8, 8, 14)])
def test_belt_teeth_sets_the_centre(client, family, pitch, t1, t2, n):
    """The centre check returns is the one that wraps exactly n teeth of belt, and
    it is the same belt sent back as center_distance (also as the page shows it, to 0.01)."""
    import math
    from app import PULLEY_SPECS, _resolve_key
    from geometry.pulley_geometry import open_belt_length
    p = PULLEY_SPECS[_resolve_key(family, pitch)]['pitch']
    d = _check(client, family=family, pitch=pitch, teeth=t1, dual=True, p2_teeth=t2, belt_teeth=n,
               center_distance=500).get_json()                  # belt_teeth wins over the centre
    centre = d['drive']['centre']
    assert d['drive']['belt_teeth'] == n and d['drive']['belt_length'] == pytest.approx(n * p)
    r1, r2 = t1 * p / (2 * math.pi), t2 * p / (2 * math.pi)
    assert open_belt_length(r1, r2, centre) == pytest.approx(n * p, abs=1e-6)
    for back in (centre, round(centre, 2)):
        again = _check(client, family=family, pitch=pitch, teeth=t1, dual=True, p2_teeth=t2,
                       center_distance=back).get_json()
        assert again['drive']['belt_teeth'] == n and again['drive']['centre'] == pytest.approx(centre, abs=1e-6)


def test_belt_teeth_reach_the_files(client):
    """The files' belt and drive downloads are of that belt, at its centre."""
    d = client.post('/api/v1/files', json={"params": dict(DRIVE, belt_teeth=90)}).get_json()
    belt = next(f for f in d['files'] if (f['part'], f['format']) == ('belt', 'dxf'))
    assert 'n_belt=90' in belt['url'] and 'center_distance=120&' not in belt['url']
    r = client.get(belt['url'])
    assert r.status_code == 200


def test_belt_teeth_out_of_range_name_the_range(client):
    """Too short to go round the pulleys, or a centre past center_distance's
    10000 mm: refused, with the belts that fit; both ends of that range work."""
    import re
    drive = dict(family="HTD", pitch="5M", teeth=24, dual=True, p2_teeth=36)
    r = _check(client, **drive, belt_teeth=40)
    assert r.status_code == 400 and r.get_json()['code'] == 'BAD_PARAMS'
    msg = r.get_json()['error']
    assert 'belt_teeth 40 is too short to go round 24 and 36 teeth' in msg, msg
    lo, hi = map(int, re.search(r'(\d+) to (\d+) teeth fit', msg).groups())
    assert lo == 50 and hi == 4030, msg            # 247.4 mm at touching pitch circles; ~20150 mm at 10000
    for n in (lo, hi):
        assert _check(client, **drive, belt_teeth=n).get_json()['drive']['belt_teeth'] == n
    r = _check(client, **drive, belt_teeth=hi + 1)
    assert r.status_code == 400 and 'over the 10000 mm centre distance limit' in r.get_json()['error']
    assert _check(client, **drive, belt_teeth=lo - 1).status_code == 400


def test_files_list_the_design(client):
    d = client.post('/api/v1/files', json={"params": DRIVE}).get_json()
    got = {(f['part'], f['format']) for f in d['files']}
    assert ('drive', 'dxf') in got and ('washer1', 'stl') in got and ('shaft2', 'dxf') in got
    assert ('washer2', 'stl') not in got                       # pulley 2 has no ring
    one = client.post('/api/v1/files', json={"params": ROUND, "parts": ["pulley1"], "formats": ["stl"]}).get_json()
    assert [(f['part'], f['format']) for f in one['files']] == [('pulley1', 'stl')]
    r = client.post('/api/v1/files', json={"params": ROUND, "parts": ["washer1"]})
    assert r.status_code == 400 and r.get_json()['code'] == 'NO_FILES'
    r = client.post('/api/v1/files', json={"params": ROUND, "formats": ["obj"]})
    assert r.status_code == 400


def test_quote_without_tokens(client):
    assert client.post('/api/v1/quote', json={"params": ROUND}).get_json() == {"tokens": False, "cost": 0}


# ── the MCP gateway on top ──────────────────────────────────────────────────

def test_gateway_lists_describes_checks(gw):
    apps = gw.list_apps()
    assert apps[0]['app'] == 'pulleys' and 'pulley1' in apps[0]['parts']
    assert gw.describe('pulleys')['title'] == 'Timing Pulley Generator'
    assert gw.check('pulleys', ROUND)['pulleys'][0]['teeth'] == 20
    with pytest.raises(GatewayError, match="unknown parameter"):
        gw.check('pulleys', {"colour": "red"})
    with pytest.raises(GatewayError, match="unknown app"):
        gw.describe('gears')


def test_gateway_export_writes_the_files(gw, tmp_path):
    out = gw.export('pulleys', dict(DRIVE, spline_ring_top=False, spline_washer=False),
                    formats=['stl', 'dxf'], parts=['pulley1', 'shaft1', 'drive'], out_dir=str(tmp_path / 'out'))
    got = {(f['part'], f['format']) for f in out['files']}
    assert got == {('pulley1', 'stl'), ('pulley1', 'dxf'), ('shaft1', 'stl'), ('shaft1', 'dxf'), ('drive', 'dxf')}
    for f in out['files']:
        data = open(f['path'], 'rb').read()
        assert len(data) == f['bytes'] > 100
    assert out['problems'] == []


def test_flange_supports_and_nubs_reach_the_stl(gw, tmp_path):
    """Print supports under a top flange printed in place, and gluing nubs on
    a separate one: listed by describe, and each changes the pulley's STL."""
    def stl(name, **extra):
        p = dict(ROUND, flange_enabled=True, flange_3dprint=True, **extra)
        out = gw.export('pulleys', p, formats=['stl'], parts=['pulley1'], out_dir=str(tmp_path / name))
        assert out['problems'] == []
        return open(out['files'][0]['path'], 'rb').read()
    in_place = stl('a', flange_top_separate=False)
    supported = stl('b', flange_top_separate=False, flange_supports_enabled=True,
                    flange_support_nozzle_dia=0.4)
    separate = stl('c', flange_top_separate=True)
    nubbed = stl('d', flange_top_separate=True, flange_nubs_enabled=True, flange_nub_count=6)
    assert supported != in_place and nubbed != separate
    # B4 (UXReview 2026-12-12, the owner's "ux pulley rec", option (a)): a separate top flange's
    # own file isn't exported to agents yet, so it is off unless asked for: one export holds both
    import struct
    def solid(b):                                   # the triangles, not the design note after them
        return b[:84 + 50 * struct.unpack('<I', b[80:84])[0]]
    assert solid(stl('e')) == solid(in_place)


def test_a_printed_top_flange_is_made_in_place_by_default(client):
    """B4: describe says so, and the files list names the pulley's STL without -1flange."""
    d = client.get('/api/v1/describe').get_json()
    p = {q['name']: q for q in d['params']}['flange_top_separate']
    assert p.get('default') is False
    printed = dict(ROUND, flange_enabled=True, flange_3dprint=True)
    one = client.post('/api/v1/files', json={"params": printed, "parts": ["pulley1"], "formats": ["stl"]}).get_json()
    assert len(one['files']) == 1 and '-1flange' not in one['files'][0]['name']
    sep = client.post('/api/v1/files', json={"params": dict(printed, flange_top_separate=True), "parts": ["pulley1"],
                                             "formats": ["stl"]}).get_json()
    assert sep['files'][0]['name'].endswith('-1flange.stl')


# small_step refuses this one by name (its "gap 65"): the ring's counterbore
# would reach the spoke voids. (Found by fuzz_pulley.py, seed 2026093014.)
GAP65 = {"family": "Imperial", "pitch": "H", "teeth": 29, "bore": 25.9, "belt_height": 24.3,
         "clearance_height": 0.19, "backlash_preset": "NONE", "bore_shape": "spline",
         "spline_type": "straight", "spline_n": 8, "spline_minor": 36, "spline_major": 40,
         "spline_width": 7, "spline_ring_top": True, "spline_ring_bottom": False, "spline_washer": True,
         "spokes_enabled": True, "spokes_hub_od": 28.4, "spokes_rim_depth": 4.1, "spokes_width": 7.0,
         "spokes_fillet_tip": 0.8, "spokes_fillet_base": 2.0, "spokes_count": 4, "spokes_height": 0.5}


def test_gateway_reports_a_file_the_app_refuses(gw, tmp_path, monkeypatch):
    """A STEP small_step refuses: the other files still come, and the refusal
    is reported in its own words, not dropped."""
    from exporters.step_worker_ss import SMALL_STEP_MIN_VERSION   # noqa: F401  (the ss build)
    monkeypatch.setenv('PULLEY_STEP_BACKEND', '')
    out = gw.export('pulleys', GAP65, formats=['step', 'stl'], parts=['pulley1'], out_dir=str(tmp_path))
    assert [(f['part'], f['format']) for f in out['files']] == [('pulley1', 'stl')]
    assert out['problems'] and 'spoke voids' in out['problems'][0], out['problems']


def _stub_http(method, url, body=None, hdrs=None):
    """A canned app for the MCP tests: the SDK runs tools on another thread,
    where the Flask test client can't be used (a real gateway talks HTTP)."""
    import json
    path = url[len(BASE):]
    if path == '/api/v1/describe':
        return 200, {}, json.dumps({'title': 'Timing Pulley Generator', 'summary': 's',
                                    'parts': [{'id': 'pulley1'}]}).encode()
    if path == '/api/v1/check':
        return 200, {}, json.dumps({'pulleys': [{'teeth': body['params']['teeth']}]}).encode()
    if path == '/api/account':
        if not hdrs.get('Authorization'):
            return 401, {}, b'{"error": "sign in required", "code": "SIGN_IN_REQUIRED"}'
        return 200, {}, json.dumps({'email': 'a@b.c', 'balance': 17}).encode()
    if path == '/api/account/device/start':
        return 200, {}, json.dumps({'device_code': 'dc', 'user_code': 'BCDF-GHJK',
                                    'verify_url_complete': BASE + '/account/device?code=BCDF-GHJK'}).encode()
    if path == '/api/account/device/poll':
        return 200, {}, json.dumps({'status': 'approved', 'token': 'tok123'}).encode()
    return 404, {}, b'{"error": "not found"}'


def test_gateway_sign_in_and_balance(tmp_path):
    gw = Gateway({'pulleys': BASE}, token=None, http=_stub_http, token_path=tmp_path / 't' / 'token')
    with pytest.raises(GatewayError, match="not signed in"):
        gw.balance('pulleys')
    with pytest.raises(GatewayError, match="call sign_in first"):
        gw.sign_in_finish('pulleys')
    start = gw.sign_in('pulleys')
    assert start['user_code'] == 'BCDF-GHJK' and 'code=BCDF-GHJK' in start['verify_url']
    assert gw.sign_in_finish('pulleys')['status'] == 'signed in'
    assert (tmp_path / 't' / 'token').read_text() == 'tok123'
    assert gw.balance('pulleys') == {'email': 'a@b.c', 'balance': 17}
    # a new gateway finds the saved token
    assert Gateway({'pulleys': BASE}, http=_stub_http, token_path=tmp_path / 't' / 'token').token == 'tok123'


def test_mcp_server_tools(tmp_path):
    pytest.importorskip('mcp')
    from cct_common.mcp_gateway import build_server
    gw = Gateway({'pulleys': BASE}, http=_stub_http, token_path=tmp_path / 'token')
    server = build_server(gw)
    tools = {t.name for t in asyncio.run(server.list_tools())}
    assert tools == {'list_apps', 'describe', 'check', 'quote', 'export', 'sign_in', 'sign_in_finish', 'balance'}
    result = asyncio.run(server.call_tool('check', {'app': 'pulleys', 'params': ROUND}))
    assert 'pulleys' in str(result)
    bad = asyncio.run(server.call_tool('describe', {'app': 'nope'}))
    assert 'unknown app' in str(bad)


# ── paying: one design, one payment (tokens on) ─────────────────────────────

def test_agent_pays_once_for_the_design(paid, tmp_path):
    """files registers the design (every file's parameters) for the signed-in
    device token; the first STL pays the STL tier, which covers the DXF."""
    from app import app
    gw = Gateway({'pulleys': BASE}, token=paid.auth['Authorization'][7:],
                 http=flask_http(paid.client), token_path=tmp_path / 'token')
    q = gw.quote('pulleys', ROUND, formats=['stl', 'dxf'])
    assert q['tokens'] is True and q['cost'] == 3 and q['fmt'] == 'stl'
    before = paid.balance()
    out = gw.export('pulleys', ROUND, formats=['stl', 'dxf'], parts=['pulley1'], out_dir=str(tmp_path / 'o'))
    assert {f['format'] for f in out['files']} == {'stl', 'dxf'} and out['design_id']
    assert before - paid.balance() == 3 == out['tokens_charged']
    again = gw.export('pulleys', ROUND, formats=['dxf'], parts=['pulley1'], out_dir=str(tmp_path / 'o2'))
    assert again['tokens_charged'] == 0 and paid.balance() == before - 3


def test_signed_out_agent_is_told_to_sign_in(paid, tmp_path):
    gw = Gateway({'pulleys': BASE}, token=None, http=flask_http(paid.client), token_path=tmp_path / 'none')
    with pytest.raises(GatewayError, match="SIGN_IN_REQUIRED"):
        gw.quote('pulleys', ROUND, formats=['stl'])
    with pytest.raises(GatewayError, match="no files downloaded"):
        gw.export('pulleys', ROUND, formats=['stl'], parts=['pulley1'], out_dir=str(tmp_path))


from test_charging import paid  # noqa: E402,F401  (the fixture)

"""test_metal_top_flange.py — M1 of UXReview's 2026-12-12 review, option (a), the owner's "ux pulley
rec": a metal top flange's hole is the hub's, so a hub as wide as the tooth tips leaves the plate
no ring. STEP refused it at download ("--top-metal: the flange's hole (r=10.0000) reaches the
tooth tips"), on a design the check had passed, and the STL's plate was a sliver inside the hub.
The check warns of it now, before Download, with (a) a hub narrower than the tips and (b) the
flanges printed, the top one with the pulley."""
import os

import pytest

# the review's design: GT2 20T, 5 mm bore, the default Ø20 hub, metal flanges
M1 = {'family': 'GT', 'pitch': '2M', 'teeth': '20', 'bore': '5', 'belt_height': '7', 'clearance_height': '1',
      'hub_od': '20', 'hub_height': '10', 'flange_enabled': '1', 'flange_3dprint': '0', 'feature_build': '1'}
WARNING = ('The hub (Ø20 mm) is wider than the tooth tips (Ø12.24 mm), so a metal top flange can\'t fit '
           'over it. Narrow the hub, or 3D print the flanges.')


def _dims(client, q):
    r = client.get('/api/dimensions', query_string=q)
    assert r.status_code == 200, r.data[:300]
    return r.get_json()


def _metal(d):
    return [w for w in d['warnings'] if 'metal top flange' in w]


def _apply(q, fix):
    from agent import _fix_params
    out = dict(q)
    for k, v in _fix_params(fix['set']).items():
        out[k] = ('1' if v else '0') if isinstance(v, bool) else str(v)
    return out


def test_a_hub_wider_than_the_tips_under_a_metal_flange_is_warned(client):
    d = _dims(client, M1)
    assert _metal(d) == [WARNING]
    a, b = d['fixes'][:2]
    assert a['set']['hub1_od'] == 12.0
    assert ('hub OD 20 → 12 mm (narrower than the tooth tips, so the metal top flange fits over it)'
            in a['changes'])
    assert b['set']['flange1_3dprint'] is True and b['set']['flange1_top_separate'] is False
    assert 'flanges: metal → 3D printed, the top one printed with the pulley' in b['changes']
    for fix in (a, b):
        assert _metal(_dims(client, _apply(M1, fix))) == []


def test_only_a_metal_top_flange_over_a_wide_hub(client):
    assert _metal(_dims(client, {**M1, 'flange_3dprint': '1'})) == []            # printed: under the hub
    assert _metal(_dims(client, {**M1, 'hub_od': '12'})) == []                   # inside the tips
    assert _metal(_dims(client, {**M1, 'hub_od': '0', 'hub_height': '0'})) == []   # no hub
    assert _metal(_dims(client, {**M1, 'feature_build': '0'})) == []             # 2D: no flanges
    two = {**M1, 'dual': 'true', 'p2_teeth': '40', 'p2_bore': '5', 'center_distance': '100',
           'p2_hub_od': '20', 'p2_hub_height': '10', 'p2_flange_enabled': '1', 'p2_flange_3dprint': '0'}
    assert _metal(_dims(client, two)) == ['Pulley 1: ' + WARNING]             # Pulley 2's tips are wider


def test_no_narrower_hub_when_it_would_not_hold_the_bore(client):
    d = _dims(client, {**M1, 'bore': '10.5', 'hub_od': '20'})         # a Ø12 hub: 0.75 mm a side
    assert _metal(d)
    assert not [f for f in d['fixes'] if 'hub1_od' in f['set'] and f['set']['hub1_od'] < 20]


def test_the_agents_check_warns_too():
    import agent
    m = agent.check(dict(M1))
    assert WARNING in m['warnings']


def test_the_step_builds_once_fixed(client, monkeypatch):
    """The refusal the review met is gone with fix (a): small_step builds the plate."""
    if not os.environ.get('SMALL_STEP_BIN'):
        pytest.skip('SMALL_STEP_BIN unset')
    monkeypatch.setenv('QUEUE_DISABLED', '1')
    r = client.get('/download/step', query_string=M1)
    assert r.status_code == 400 and b'reaches the tooth tips' in r.data      # as the review found it
    a = _dims(client, M1)['fixes'][0]
    r = client.get('/download/step', query_string=_apply(M1, a))
    assert r.status_code == 200, r.data[:300]

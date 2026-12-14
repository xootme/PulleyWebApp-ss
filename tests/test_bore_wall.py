"""test_bore_wall.py — B3 of UXReview's 2026-12-12 review, option (a), the owner's "ux pulley rec":
a round bore, D-flat or keyway that leaves under 1.5 mm of wall above the tooth root (the owner's
"pulley wall b"; a spline keeps its own 1 mm), or cuts through it, is warned of on one pulley or two, in 2D and 3D, on the page's check and the agents'
alike, with two Auto-fixes: (a) the largest bore that leaves the wall, (b) the fewest more teeth.
The Bore field's own limit line measures from the root too (templates/index.html _validateBore)."""
import math

import pytest

XL10 = {'family': 'Imperial', 'pitch': 'XL', 'teeth': '10', 'belt_height': '10', 'clearance_height': '3',
        'feature_build': '1'}                       # root Ø12.36
GT24_KEY = {'family': 'GT', 'pitch': '2M', 'teeth': '24', 'bore': '12', 'hub_keyway_w': '4',
            'hub_keyway_h': '1.8', 'belt_height': '10', 'clearance_height': '3', 'feature_build': '1'}  # root Ø13.24


def _dims(client, q):
    r = client.get('/api/dimensions', query_string=q)
    assert r.status_code == 200, r.data[:300]
    return r.get_json()


def _wall(d):
    return [w for w in d['warnings'] if 'tooth root' in w or 'under the teeth' in w]


def _apply(q, fix):
    from agent import _fix_params
    return {**q, **{k: str(v) for k, v in _fix_params(fix['set']).items()}}


def test_a_bore_through_the_root_is_warned_with_two_ways_out(client):
    q = {**XL10, 'bore': '14'}
    d = _dims(client, q)
    assert _wall(d) == ['The bore (Ø14 mm) cuts through the tooth root (Ø12.36 mm): the teeth would come '
                        'loose. Use a smaller bore or more teeth.']
    a, b = d['fixes']
    assert a['set']['bore'] == 9.3 and 'bore 14 → 9.3 mm (leaves a 1.5 mm wall under the teeth)' in a['changes']
    assert b['set']['teeth'] == 13 and 'bore' not in b['set']
    assert any(c.startswith('teeth 10 → 13 (root Ø') for c in b['changes'])
    for fix in (a, b):                              # each clears it
        assert _wall(_dims(client, _apply(q, fix))) == []


def test_a_thin_wall_says_how_thin(client):
    d = _dims(client, {**XL10, 'bore': '10.6'})
    assert _wall(d) == ['The bore (Ø10.6 mm) leaves a 0.88 mm wall under the teeth (root Ø12.36 mm); it '
                        'needs at least 1.5 mm. Use a smaller bore or more teeth.']
    assert _wall(_dims(client, {**XL10, 'bore': '9.3'})) == []           # 1.53 mm


def test_a_1_2_mm_wall_is_too_thin(client):
    """The review's case (c): XL 10T with a 10 mm bore, 1.18 mm of wall, passed with 1 mm."""
    assert _wall(_dims(client, {**XL10, 'bore': '10'})) == [
        'The bore (Ø10 mm) leaves a 1.18 mm wall under the teeth (root Ø12.36 mm); it needs at least 1.5 mm. '
        'Use a smaller bore or more teeth.']


def test_a_keyway_counts_to_its_corners(client):
    d = _dims(client, GT24_KEY)
    reach = 2 * math.hypot(6 + 1.8, 2)
    assert _wall(d) == [f'The bore and its keyway reach Ø{reach:.2f} mm and cut through the tooth root '
                        '(Ø13.24 mm): the teeth would come loose. Use a smaller bore or more teeth.']
    a, b = d['fixes']
    assert a['set']['bore'] == pytest.approx(5.8)   # the key (4 × 1.8) stays, within the page's 75 % cap
    for fix in (a, b):
        assert _wall(_dims(client, _apply(GT24_KEY, fix))) == []
    # the same bore without its key fits a 32T's root easily
    plain = {k: v for k, v in GT24_KEY.items() if not k.startswith('hub_keyway')}
    assert _wall(_dims(client, {**plain, 'teeth': '32'})) == []


def test_a_d_flat_is_the_round_bores_wall(client):
    """A flat cuts inside the bore's circle: the wall is the round bore's, warned of the same."""
    flat = {'hub_flat_depth': '0.5'}
    assert _wall(_dims(client, {**XL10, 'bore': '9.3', **flat})) == []
    assert _wall(_dims(client, {**XL10, 'bore': '10.6', **flat})) == _wall(_dims(client, {**XL10, 'bore': '10.6'}))


def test_one_pulley_two_pulleys_2d_and_the_agents_all_warn(client):
    import agent
    q = {**XL10, 'bore': '14'}
    assert _wall(_dims(client, {**q, 'feature_build': '0'}))                  # 2D
    dual = {**XL10, 'teeth': '30', 'bore': '8', 'dual': 'true', 'p2_teeth': '10', 'p2_bore': '14',
            'center_distance': '100'}
    d = _dims(client, dual)
    assert [w for w in _wall(d)] and all(w.startswith('Pulley 2: ') for w in _wall(d))
    assert any(f['set'].get('p2_bore') == 9.3 for f in d['fixes'])
    m = agent.check(dict(q))                                                  # MCP's check
    assert any('cuts through the tooth root' in w for w in m['warnings'])
    assert m['fixes'] and m['fixes'][0]['params']['bore'] == 9.3


def test_two_ways_to_more_teeth_on_one_pulley_take_the_more(client):
    """B3's (b) and the teeth in mesh both ask Pulley 2 for teeth: one option, the larger count."""
    dual = {**XL10, 'teeth': '30', 'bore': '8', 'dual': 'true', 'p2_teeth': '10', 'p2_bore': '14',
            'center_distance': '100'}
    import re
    for f in _dims(client, dual)['fixes']:
        if 'p2_teeth' in f['set']:
            asked = {int(m) for c in f['changes'] for m in re.findall(r'teeth \d+ → (\d+) \(', c)}
            assert asked == {f['set']['p2_teeth']}, f


def test_a_spline_and_spokes_keep_their_own_rules(client):
    spokes = {**XL10, 'teeth': '30', 'bore': '17', 'spokes_enabled': '1', 'spokes_count': '5',
              'spokes_hub_od': '20', 'spokes_rim_depth': '2', 'spokes_width': '3'}
    assert not [w for w in _wall(_dims(client, spokes)) if 'The bore' in w]

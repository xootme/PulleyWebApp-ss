"""M9 of UXReview's 2026-12-12 review, the owner's "ux pulley rec":
(b) the check echoes what is built (the bore, a D-flat, a keyway, the hub), on the page's
    Dimensions readout and in the agents' check, so either can confirm it before paying;
(a) agents ask for an ISO 773 keyway with hub_keyway "iso", sized as the page's ISO Key
    button sizes it: one table, the page's and geometry/iso_keys.py's, kept equal here."""
import re

import pytest

from geometry import iso_keys

ROUND = {'family': 'GT', 'pitch': '2M', 'teeth': '30', 'bore': '12', 'belt_height': '6',
         'clearance_height': '1', 'feature_build': '1'}


@pytest.fixture
def page(client, monkeypatch):
    monkeypatch.setenv('QUEUE_DISABLED', '1')
    return client.get('/').get_data(as_text=True)


def test_the_page_and_the_server_share_one_iso_773_table(page):
    body = re.search(r"function applyISO773Default\(n\).*?const table = \[(.*?)\];", page, re.S).group(1)
    rows = [tuple(float(x) for x in m.split(',')) for m in re.findall(r"\[\s*([\d.,\s]+?)\s*\]", body)]
    assert rows == [tuple(float(x) for x in r) for r in iso_keys.TABLE]
    assert "Math.round((t2 + r) * 10) / 10" in body or "Math.round((t2 + r) * 10) / 10" in page


@pytest.mark.parametrize('bore, want', [(5, (2.0, 1.2)), (12, (4.0, 2.0)), (12.5, (5.0, 2.6)),
                                        (130, (32.0, 8.0)), (200, (32.0, 8.0))])
def test_the_key_for_a_bore(bore, want):
    assert iso_keys.keyway(bore) == want


def _dims(client, q):
    r = client.get('/api/dimensions', query_string=q)
    assert r.status_code == 200, r.data[:300]
    return r.get_json()['pulleys'][0]


def test_the_check_echoes_what_is_built(client):
    p = _dims(client, {**ROUND, 'hub_keyway_w': '4', 'hub_keyway_h': '2', 'hub_od': '24', 'hub_height': '10'})
    assert (p['bore'], p['keyway_width'], p['keyway_depth'], p['hub_od'], p['hub_height']) == (12, 4, 2, 24, 10)
    assert 'flat_depth' not in p
    p = _dims(client, {**ROUND, 'bore': '5', 'hub_flat_depth': '0.5'})
    assert p['bore'] == 5 and p['flat_depth'] == 0.5 and 'keyway_width' not in p and 'hub_od' not in p
    p = _dims(client, {**ROUND, 'hub_od': '24', 'hub_height': '10', 'feature_build': '0'})
    assert 'hub_od' not in p                                   # 2D builds no hub
    sp = _dims(client, {**ROUND, 'bore_shape': 'spline', 'spline_type': 'hex', 'spline_af': '12.7'})
    assert 'bore' not in sp                                    # a spline's own rows say it


def test_the_readout_has_the_rows(page):
    rows = re.search(r"const DIM_ROWS = \[(.*?)\n\];", page, re.S).group(1)
    for key, label in (('bore', 'Bore'), ('flat_depth', 'D-flat depth'), ('keyway_width', 'Keyway width × depth'),
                       ('hub_od', 'Hub diameter'), ('hub_height', 'Hub height')):
        assert re.search(r"\['" + key + r"',\s+'" + re.escape(label) + "'", rows), key


def test_agents_ask_for_an_iso_keyway(client):
    import agent
    d = client.get('/api/v1/describe').get_json()
    p = {q['name']: q for q in d['params']}['hub_keyway']
    assert p['choices'] == ['iso'] and p['per_part'] is True
    m = agent.check({**ROUND, 'hub_keyway': 'iso'})
    assert (m['pulleys'][0]['keyway_width'], m['pulleys'][0]['keyway_depth']) == (4, 2)
    listed = agent.files({**ROUND, 'hub_keyway': 'iso'}, ['pulley1'], ['stl'])
    params = listed[0][3]
    assert params['hub_keyway_w'] == '4' and params['hub_keyway_h'] == '2' and 'hub_keyway' not in params
    two = agent.check({**ROUND, 'dual': 'true', 'p2_teeth': '60', 'p2_bore': '20', 'center_distance': '150',
                       'p2_hub_keyway': 'iso'})
    assert 'keyway_width' not in two['pulleys'][0]
    assert (two['pulleys'][1]['keyway_width'], two['pulleys'][1]['keyway_depth']) == (6, 3.1)

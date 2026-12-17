"""A hub screw count of inf, -inf, 1e309 or nan (Gear's report, 2026-12-16; the owner's "a").
int() of one raised OverflowError (nan: ValueError) in both readers, set_screw.parse and
app._parse_hub_params. The page's links were refused first, by labels.check; the STEP jobs (the
design as JSON) and the 3D preview were not, so they failed a job or gave Python's words. Now:
- both readers take such a count as no screws, and the hub reader never more than 2;
- those routes run the same check first: a 400 naming the setting, before a job starts.
(The add-ins' download routes this also covered were removed, 2026-12-17.)"""
import pytest

from app import _parse_hub_params
from geometry import set_screw

BAD = ['inf', '-inf', '1e309', 'nan', 'Infinity']
DESIGN = {'family': 'GT', 'pitch': '2M', 'teeth': '20', 'bore': '5', 'belt_height': '6',
          'hub_od': '16', 'hub_height': '8', 'hub_screw_size': 'M3', 'hub_screw_hold': 'thread',
          'hub_screw_count': '1'}


@pytest.mark.parametrize('count', BAD)
def test_set_screw_parse_takes_a_count_past_float_range_as_no_screws(count):
    assert set_screw.parse({**DESIGN, 'hub_screw_count': count}) is None
    assert set_screw.parse({**DESIGN, 'p2_hub_screw_size': 'M3', 'p2_hub_screw_count': count}, 'p2_') is None


def test_set_screw_parse_still_gives_the_screw_for_a_count():
    ss = set_screw.parse(DESIGN)
    assert ss is not None and ss.size == 'M3'


@pytest.mark.parametrize('count, want', [('inf', 0), ('-inf', 0), ('1e309', 0), ('nan', 0), ('Infinity', 0),
                                         ('-1', 0), ('0', 0), ('1', 1), ('2', 2), ('3', 2),
                                         ('99999999999999999999', 2)])
def test_the_hub_reader_takes_0_to_2_screws(count, want):
    assert _parse_hub_params({**DESIGN, 'hub_screw_count': count})[3] == want


def _refused(r):
    assert r.status_code == 400, (r.status_code, r.get_data(as_text=True)[:300])
    d = r.get_json()
    assert d['field'] == 'hub1_screw_count' and 'Number of Screws' in d['error'], d
    assert 'traceback' not in d and 'convert' not in d['error'], d


@pytest.mark.parametrize('count', BAD)
def test_the_3d_preview_names_the_setting(client, count):
    _refused(client.get('/api/preview-stl', query_string={**DESIGN, 'hub_screw_count': count}))


@pytest.mark.parametrize('path', ['/api/download/step-async', '/api/download/all-step-async'])
@pytest.mark.parametrize('count', BAD)
def test_a_step_job_is_refused_before_it_starts(client, path, count):
    r = client.post(path, json={**DESIGN, 'hub_screw_count': count})
    _refused(r)
    assert 'job_id' not in r.get_json()

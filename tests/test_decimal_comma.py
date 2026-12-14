"""B1 of UXReview's 2026-12-12 Pulley review (the owner's "ux pulley rec", then "b1 words ok,
comma always decimal"): a decimal comma is a decimal point.

cct_common 0.96.1's cct_numbers.js does it on the page (one script tag; typed for real in
tests/browser/dims_ui.js), and cct_common.numbers.decimal_text for the agents' parameters.
These check that Pulley carries both: the tag on every page with number fields, and an AI's
"5,5" read as 5.5 by check and the files list.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGES = ['templates/index.html', 'templates/onshape_panel.html']


@pytest.mark.parametrize('page', PAGES)
def test_every_page_with_number_fields_loads_cct_numbers(page):
    html = (ROOT / page).read_text(encoding='utf-8')
    assert re.search(r'<input[^>]*type="number"', html)
    assert '<script src="/static/cct/cct_numbers.js"></script>' in html


def test_no_other_page_has_number_fields():
    """A new page with number fields must load the script too (add it to PAGES)."""
    pages = sorted(str(p.relative_to(ROOT)).replace('\\', '/')
                   for p in (ROOT / 'templates').glob('*.html')
                   if re.search(r'<input[^>]*type="number"', p.read_text(encoding='utf-8')))
    assert pages == sorted(PAGES)


def test_the_script_is_served():
    from app import app
    r = app.test_client().get('/static/cct/cct_numbers.js')
    assert r.status_code == 200 and b'CCTNumbers' in r.data


ROUND = {'family': 'GT', 'pitch': '2M', 'teeth': 20, 'belt_height': 10, 'clearance_height': 3}


def _check(bore):
    from app import app
    return app.test_client().post('/api/v1/check', json={'params': {**ROUND, 'bore': bore}})


def test_an_agents_decimal_comma_is_a_point():
    """The agents' check reads "5,5" as 5.5 (cct_common.agent_api's coerce), not 55."""
    comma, point, fifty_five = (_check(b) for b in ('5,5', '5.5', '55'))
    assert comma.status_code == point.status_code == 200
    assert comma.get_json() == point.get_json() != fifty_five.get_json()


def test_an_agents_unclear_number_is_refused():
    r = _check('1.234,5')
    assert r.status_code == 400 and 'must be a number' in r.get_data(as_text=True)

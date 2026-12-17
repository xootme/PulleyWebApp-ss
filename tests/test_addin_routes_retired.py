"""The old add-ins' download routes and their weekly trial are gone (the owner, 2026-12-17).

POST /api/download/stl, /step and /dxf took a design under "params" with a machine id, and,
with tokens off, counted it against a weekly trial (POST /api/trial/register, GET
/api/trial/status). Nothing called them any more (the rebuilt add-ins use /api/v1/), and the DXF
one had failed every request. The page's own downloads (/download/*, the STEP jobs, the bundle)
and /api/v1/ are untouched."""
import pytest

RETIRED = [
    ('POST', '/api/download/stl'),
    ('POST', '/api/download/step'),
    ('POST', '/api/download/dxf'),
    ('POST', '/api/trial/register'),
    ('GET', '/api/trial/status'),
]
DESIGN = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'bore': '8', 'belt_height': '10'}


@pytest.mark.parametrize('method, path', RETIRED, ids=[f'{m} {p}' for m, p in RETIRED])
def test_the_old_addin_routes_answer_404(client, method, path):
    r = client.open(path, method=method, query_string={'mid': 'm1'},
                    json={'machine_id': 'm1', 'mid': 'm1', 'fmt': 'step', 'params': DESIGN})
    assert r.status_code == 404, (path, r.status_code, r.data[:200])


def test_no_route_of_the_app_is_an_old_addin_one():
    import app as A
    rules = {(r.rule, m) for r in A.app.url_map.iter_rules() for m in r.methods}
    assert not [(p, m) for m, p in RETIRED if (p, m) in rules]
    assert not [r for r, _ in rules if r.startswith('/api/trial/')]


def test_the_pages_own_downloads_stay(client):
    q = '&'.join(f'{k}={v}' for k, v in DESIGN.items())
    for path in ('/download/stl', '/download/dxf'):
        r = client.get(f'{path}?{q}')
        assert r.status_code == 200, (path, r.status_code, r.data[:200])

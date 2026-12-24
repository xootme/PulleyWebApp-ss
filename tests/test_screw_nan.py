"""nan and inf in the threaded-hole settings are refused in words, with the default as the Auto-fix; an
ordinary number is still held to its limits (the owner's "screw nan yes", 2026-12-24)."""
import pytest

import app as A
from geometry import labels, set_screw

SETTINGS = [('thread_engagement', 'Thread Engagement', '50'), ('hex_flat', 'Hex Flats', '82')]
BAD = ['nan', 'inf', '-inf', '1e309']


@pytest.fixture
def client():
    A.app.config['TESTING'] = True
    return A.app.test_client()


@pytest.mark.parametrize('key, name, default', SETTINGS)
@pytest.mark.parametrize('bad', BAD)
def test_refused_with_the_default(client, key, name, default, bad):
    want = {'error': f'{name} must be a whole number.', 'field': key, 'fix': default}
    with pytest.raises(labels.SettingError) as e:
        set_screw.thread_settings({key: bad})
    assert (str(e.value), e.value.field, e.value.fix) == tuple(want.values())
    for path in ('/api/screws', '/api/dimensions', '/download/stl'):
        r = client.get(path, query_string={key: bad})
        assert (r.status_code, r.get_json()) == (400, want), path
    r = client.post('/api/download/step-async', json={key: bad})
    assert (r.status_code, r.get_json()) == (400, want)


def test_ordinary_numbers_are_held_to_their_limits():
    read = lambda **a: tuple(set_screw.thread_settings(a).values())[1:]      # noqa: E731
    assert read(thread_engagement='140', hex_flat='10') == (100.0, 78.0)
    assert read(thread_engagement='-5', hex_flat='1e300') == (0.0, 92.0)
    assert read(thread_engagement='', hex_flat='x') == (50.0, 82.0)
    assert read(thread_engagement='60', hex_flat='85') == (60.0, 85.0)

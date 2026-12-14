"""The page's Orbitron 900 is the app's own (cct_common 0.99.0's cct_fonts.css), never Google's:
a font from fonts.googleapis.com sends each visitor's IP address to Google before any consent
(the owner's "tool fonts yes" / "orbitron yes", 2026-12-13; campaign 2026-12-14-cct-common-0990-sync).
tests/browser/parity_ui.js checks the face really loads and the 3D MODE label uses it."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_page_asks_nothing_of_google_fonts(client):
    google = re.compile(r'fonts\.(googleapis|gstatic)\.com')
    for path in ('/', '/onshape'):
        r = client.get(path)
        assert r.status_code == 200, path
        assert not google.search(r.get_data(as_text=True)), path
    for f in (ROOT / 'templates').glob('*.html'):          # the queue page too (served behind the queue)
        assert not google.search(f.read_text(encoding='utf-8')), f.name


def test_the_page_loads_the_apps_own_orbitron(client):
    page = client.get('/').get_data(as_text=True)
    assert '<link rel="stylesheet" href="/static/cct/cct_fonts.css">' in page
    css = client.get('/static/cct/cct_fonts.css')
    assert css.status_code == 200
    text = css.get_data(as_text=True)
    assert 'font-family: "Orbitron"' in text and 'font-weight: 900' in text
    woff = re.search(r'url\("([^"]+\.woff2)"\)', text).group(1)
    font = client.get('/static/cct/' + woff)
    assert font.status_code == 200 and font.mimetype == 'font/woff2' and len(font.data) > 5000

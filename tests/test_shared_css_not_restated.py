"""The app's own CSS restates no selector cct_common's shared sheets define (the CCT formatting
standard, cct_common 0.100.0, docs/FORMATTING.md; the owner's "pulley account a", 2026-12-14):
a restated selector stops a shared fix arriving here, as style.css's copies of .cct-account and
.cct-account-balance did. The same rule as format_check.js's "override" (same selector, same
@media, each selector of a list on its own), read from the files; parity_ui runs format_check.js
on the page itself."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = [ROOT / 'cct_common' / 'static' / 'cct_theme.css', ROOT / 'cct_common' / 'static' / 'cct_layout.css']


def _norm(sel):
    return re.sub(r'\s*([,>+~])\s*', r'\1', re.sub(r'\s+', ' ', sel)).strip()


def selectors(css, media=''):
    """{(media, selector)} of every style rule, @media blocks opened, other @-blocks skipped."""
    css = re.sub(r'/\*.*?\*/', '', css.replace('\r\n', '\n'), flags=re.S)
    out, i = set(), 0
    while True:
        at = css.find('{', i)
        if at < 0:
            return out
        head = re.sub(r'\s+', ' ', css[i:at]).strip()
        depth, j = 1, at + 1
        while depth and j < len(css):
            depth += {'{': 1, '}': -1}.get(css[j], 0)
            j += 1
        body = css[at + 1:j - 1]
        if head.startswith('@media'):
            out |= selectors(body, media + '@' + head[len('@media'):].strip())
        elif head and not head.startswith('@'):
            out |= {(media, _norm(s)) for s in head.split(',') if s.strip()}
        i = j


def app_sheets():
    """The app's own sheets the page links (not /static/cct/*)."""
    page = (ROOT / 'templates' / 'index.html').read_text(encoding='utf-8')
    hrefs = re.findall(r'<link rel="stylesheet" href="/static/([^"?]+)', page)
    return [ROOT / 'static' / h for h in hrefs if not h.startswith('cct/')]


def test_the_page_links_its_own_sheet():
    assert [p.name for p in app_sheets()] == ['style.css']


def test_the_apps_css_restates_no_shared_selector():
    shared = set().union(*(selectors(p.read_text(encoding='utf-8')) for p in SHARED))
    assert ('', '.cct-account') in shared and ('', '.cct-account-balance') in shared   # the reader reads them
    for sheet in app_sheets():
        hit = sorted(selectors(sheet.read_text(encoding='utf-8')) & shared)
        assert hit == [], f'{sheet.name} restates the shared {hit}'

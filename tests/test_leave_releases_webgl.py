"""Leaving the page releases the 3D view's WebGL context, now in cct_common's viewer (0.98.0; it
replaced the page's own _releaseGlOnLeave of 6c96bcb). Kept in the back/forward cache, the page
keeps its 3D view.

What this does NOT do: cure design 1007's stall. The 2026-12-14 profile showed pagehide fires
26-99 s after the navigation starts, after the stall (tests/test_draw_on_demand.py and
roundtrip_ui hold the cure: the page draws on demand). This keeps the release itself honest."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VIEWER = ROOT / 'cct_common' / 'static' / 'cct_viewer3d.js'
NODE = shutil.which('node')


def test_the_page_listens_for_leaving(client):
    """The page's 3D view is the vendored viewer, and that viewer listens for pagehide."""
    page = client.get('/').get_data(as_text=True)
    assert re.search(r"const \{ createViewer \} *= await import\('/static/cct/cct_viewer3d\.js'\)", page)
    assert 'window.addEventListener("pagehide", (e) => {' in VIEWER.read_text(encoding='utf-8')


def _release_block():
    src = VIEWER.read_text(encoding='utf-8')
    m = re.search(r'\n( *)if \(typeof window\.addEventListener === "function"\) \{\n.*?\n\1\}\n', src, re.S)
    assert m, "the viewer's pagehide block"
    return m.group(0)


@pytest.mark.skipif(not NODE, reason='needs Node (the browser harnesses\' runtime)')
def test_leaving_for_good_releases_the_context_and_the_cache_keeps_it(tmp_path):
    js = r"""
const listeners = {};
const window = { addEventListener: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); } };
let lost = 0;
const renderer = { forceContextLoss() { lost++; } };
let gone = false;
""" + _release_block() + r"""
const fire = persisted => (listeners.pagehide || []).forEach(fn => fn({ persisted }));
const seen = {};
fire(true);  seen.cached = lost;                 // back/forward cache: kept
fire(false); seen.left = lost;                   // left for good: released
fire(false); seen.again = lost;                  // once only
seen.gone = gone;
console.log(JSON.stringify(seen));
"""
    path = tmp_path / 'run.js'
    path.write_text(js, encoding='utf-8')
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {'cached': 0, 'left': 1, 'again': 1, 'gone': True}

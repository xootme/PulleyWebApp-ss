"""Leaving the page releases the 3D view's WebGL context (the owner's "pulley impossible a",
2026-12-13). cct_common's viewer draws every frame, hidden or not; on software WebGL the next page
waited 35-50 s for Chrome to work off design 1007's frames (roundtrip_ui, lane 2), and 2.0 s with
the context released. Kept in the back/forward cache, the page keeps its 3D view.
tests/browser/roundtrip_ui.js meets it for real (design 1007 in its lane 2)."""
import json
import re
import shutil
import subprocess

import pytest

NODE = shutil.which("node")


def _page(client):
    return client.get('/').get_data(as_text=True)


def test_the_page_listens_for_leaving(client):
    page = _page(client)
    assert "window.addEventListener('pagehide', _releaseGlOnLeave);" in page


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_leaving_for_good_releases_the_context_and_the_cache_keeps_it(client, tmp_path):
    m = re.search(r"\nfunction _releaseGlOnLeave\(.*?\r?\n}\r?\n", _page(client), re.S)
    assert m, '_releaseGlOnLeave'
    src = "let threeRenderer = null; const lost = [];\n" + m.group(0) + r"""
const seen = {};
_releaseGlOnLeave({ persisted: false }); seen.noViewer = lost.length;            // 2D only: nothing to release
threeRenderer = { forceContextLoss() { lost.push(1); } };
_releaseGlOnLeave({ persisted: true }); seen.cached = lost.length;                // back/forward cache: kept
_releaseGlOnLeave({ persisted: false }); seen.left = lost.length;                // left for good: released
console.log(JSON.stringify(seen));
"""
    path = tmp_path / 'run.js'
    path.write_text(src, encoding='utf-8')
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {'noViewer': 0, 'cached': 0, 'left': 1}

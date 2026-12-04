"""A hex or spline bore's top retaining ring starts OFF on the page, as in the connector (agent.py:
no default) and the server (app.py _ring_faces: no ring key, no ring): the owner's "ring default
off", 2026-12-04 (Controller's task, after CCTCommon's survey). The page's box starts unticked, and
a link that names no ring opens with none, whatever the box showed before; a link that names
either ring, or the older single spline_ring, keeps what it says. "Make counterbore" stays on by
default: it only applies under a ring. boreFromLink runs in Node, lifted out of the served page
with cct_common's js_extract."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
ROOT = Path(__file__).resolve().parent.parent

RUN = r"""
const { buildCallable } = require(process.argv[2]);
const cases = JSON.parse(process.argv[4]);
let els = {};
const el = id => els[id] || (els[id] = { id, checked: false, value: '', tagName: 'INPUT', dataset: {} });
globalThis.document = { getElementById: el };
const boreFromLink = buildCallable(process.argv[3], ['_linkOn', '_oldRing', 'boreFromLink'], {
  preamble: process.argv[5], returns: 'boreFromLink' });
const out = {};
for (const [name, q, pre] of cases) {
  els = {};
  for (const n of [1, 2]) { el(`spline${n}_ring_top`).checked = true; el(`spline${n}_ring_bottom`).checked = true; }
  const n = pre ? 2 : 1;
  boreFromLink(new URLSearchParams(q), n, pre);
  out[name] = [el(`spline${n}_ring_top`).checked, el(`spline${n}_ring_bottom`).checked];
}
console.log(JSON.stringify(out));
"""

CASES = [
    ("no ring key", "bore_shape=spline&spline_type=hex&spline_af=12.7", ""),
    ("no ring key, pulley 2", "p2_bore_shape=spline&p2_spline_type=hex&p2_spline_af=12.7", "p2_"),
    ("top named", "bore_shape=spline&spline_ring_top=1", ""),
    ("bottom only named", "bore_shape=spline&spline_ring_top=0&spline_ring_bottom=1", ""),
    ("old single choice", "bore_shape=spline&spline_ring=top", ""),
    ("old single choice: none", "bore_shape=spline&spline_ring=none", ""),
]


@pytest.fixture
def page(client, monkeypatch):
    monkeypatch.setenv('QUEUE_DISABLED', '1')
    return client.get('/').get_data(as_text=True)


def test_the_top_ring_box_starts_unticked(page):
    for n in (1, 2):
        ring = re.search(rf'<input[^>]*id="spline{n}_ring_top"[^>]*>', page)
        cb = re.search(rf'<input[^>]*id="spline{n}_cb_top"[^>]*>', page)
        assert ring and cb, n
        assert ' checked' not in ring.group(0), ring.group(0)
        assert ' checked' in cb.group(0), cb.group(0)          # the counterbore under a ring stays on


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_link_without_a_ring_opens_with_none(page, tmp_path):
    scripts = [s for s in re.findall(r"<script>(.*?)</script>", page, re.S) if "function boreFromLink(" in s]
    assert len(scripts) == 1
    src = tmp_path / "page.js"
    src.write_text(scripts[0], encoding="utf-8")
    keys = re.search(r"const SPLINE_KEYS = \[[^\]]*\];", scripts[0], re.S)
    assert keys
    run = tmp_path / "run.js"
    run.write_text(RUN, encoding="utf-8")
    out = subprocess.run([NODE, str(run), str(ROOT / "cct_common" / "js_extract.js"), str(src),
                          json.dumps(CASES), keys.group(0) + "\nconst showBoreShape = () => {};"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {          # [top, bottom], each box ticked before the link
        "no ring key": [False, False],
        "no ring key, pulley 2": [False, False],
        "top named": [True, False],
        "bottom only named": [False, True],
        "old single choice": [True, False],
        "old single choice: none": [False, False],
    }

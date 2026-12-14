"""roundtrip_ui's import step checks the file reached the page (combined gate run 2, 2026-12-14:
design 1014's 2d.dxf never got into the page's file input, the page's import quietly did nothing,
and the harness compared a blank page, 40 false differences). The step, run in Node with a stub
page: a file that arrives late is tried again; one that never arrives, and an import the page
refuses, each fail with what really happened."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


def _block():
    src = (ROOT / 'tests' / 'browser' / 'roundtrip_ui.js').read_text(encoding='utf-8').replace('\r\n', '\n')
    m = re.search(r'\n *// begin import\n.*?\n *// end import\n', src, re.S)
    assert m, 'the import step'
    return m.group(0)


def _run(tmp_path, arrives_on, status=''):
    js = r"""
const seed = 1014, ext = '2d.dxf', file = 'x.dxf';
const rec = { problems: [] };
let sets = 0, imports = 0;
const send = async (method) => { if (method === 'DOM.setFileInputFiles') sets++;
  return { result: { root: { nodeId: 1 }, nodeId: 2 } }; };
const settled = async () => {};
const js = async (expr) => {
  if (expr.includes('files.length')) return sets >= ARRIVES ? 1 : 0;
  if (expr === 'executeImport()') { imports++; return 1; }
  if (expr.includes('import-status')) return STATUS;
  return 1;
};
const ARRIVES = __ARRIVES__, STATUS = __STATUS__;
let compared = false;
(async () => {
  for (const _ of [1]) {
""" + _block() + r"""
    compared = true;
  }
  console.log(JSON.stringify({ sets, imports, compared, problems: rec.problems }));
})();
"""
    js = js.replace('__ARRIVES__', str(arrives_on)).replace('__STATUS__', json.dumps(status))
    path = tmp_path / 'run.js'
    path.write_text(js, encoding='utf-8')
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_file_that_arrives_is_imported_and_compared(tmp_path):
    assert _run(tmp_path, 1) == {'sets': 1, 'imports': 1, 'compared': True, 'problems': []}
    assert _run(tmp_path, 2) == {'sets': 2, 'imports': 1, 'compared': True, 'problems': []}


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_file_that_never_arrives_says_so(tmp_path):
    r = _run(tmp_path, 99)
    assert (r['sets'], r['imports'], r['compared']) == (3, 0, False)
    assert r['problems'] == ["import 2d.dxf: the file never reached the page's file input (3 tries)"]


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_refused_import_says_the_pages_words(tmp_path):
    r = _run(tmp_path, 1, 'Please select a file first.')
    assert (r['imports'], r['compared']) == (1, False)
    assert r['problems'] == ['import 2d.dxf: the page says: Please select a file first.']

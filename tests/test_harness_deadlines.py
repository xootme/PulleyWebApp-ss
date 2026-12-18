"""A harness that hangs says where it was, and one stopped for time is reported as stopped.

The msi night of 2026-12-17: parity_ui sat 30 minutes with no output at all (its usual time is under
70 s) until tools/harnesses.py stopped it, and the runner logged the stop as "(no output, exit 1)":
stop() waits for the tree after its kill, so "the timer has ended" was still false when the
harness was gone. Now the timer says so itself, and parity_ui puts a deadline on every Chrome call
(lib/stall_report.js's within) and on its whole run, naming the last check it reached and quoting
the dev server's log. Test tooling only: nothing is retried, and a stall still fails."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / 'tests' / 'browser' / 'lib' / 'stall_report.js'
PARITY = ROOT / 'tests' / 'browser' / 'parity_ui.js'
NODE = shutil.which('node')
needs_node = pytest.mark.skipif(not NODE, reason='needs Node (the browser harnesses\' runtime)')


def node(script, tmp_path):
    """The script's printed JSON and how long node ran (a timer left behind keeps node alive)."""
    run = tmp_path / 'run.js'
    run.write_text(f'const S = require({json.dumps(str(MODULE))});\n' + script, encoding='utf-8')
    t0 = time.monotonic()
    out = subprocess.run([NODE, str(run)], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout), time.monotonic() - t0


@needs_node
def test_a_promise_with_no_answer_fails_saying_what_it_waited_on(tmp_path):
    got, secs = node(r"""
let step = 'before';
const p = S.within(new Promise(() => {}), 200, () => `no answer to Runtime.evaluate, ${step}`);
step = 'after "fonts"';
p.then(() => console.log(JSON.stringify('answered')), e => console.log(JSON.stringify(e.message)));
""", tmp_path)
    assert got == 'no answer to Runtime.evaluate, after "fonts"'       # said when time ran out
    assert secs < 20


@needs_node
def test_an_answered_promise_keeps_its_value_and_leaves_no_timer(tmp_path):
    got, secs = node(r"""
S.within(new Promise(r => setTimeout(() => r(7), 50)), 25000, 'late')
  .then(v => console.log(JSON.stringify(v)), e => console.log(JSON.stringify(e.message)));
""", tmp_path)
    assert got == 7
    assert secs < 20                         # node ended at once: the 25 s timer was cleared


def test_parity_ui_puts_a_deadline_on_every_chrome_call_and_on_its_run():
    src = PARITY.read_text(encoding='utf-8').replace('\r\n', '\n')
    assert "const { logTail, within } = require('./lib/stall_report');" in src
    assert 'const CALL_MS = 60000;' in src and 'const RUN_MS = 10 * 60000;' in src
    assert src.count('ws.send(') == 1                                      # every call goes through send
    assert 'return within(new Promise(r => { pending.set(i, r); ws.send(' in src
    assert 'const runLimit = setTimeout(() => stopped(`parity_ui stopped after' in src
    assert 'function finish(errors) {\n  clearTimeout(runLimit);' in src
    assert "main().catch(e => stopped(" in src
    # what a stop says: the last check reached and the server's log
    assert 'lastStep()}\\n${serverLog()}' in src
    assert "logTail(process.env.HARNESS_SERVER_LOG" in src


def test_the_module_reaches_parity_ui():
    sys.path.insert(0, str(ROOT / 'tools'))
    import affected
    assert affected.harnesses_for(['tests/browser/lib/stall_report.js']) == ['parity_ui', 'roundtrip_ui']


def test_a_harness_stopped_for_time_is_reported_as_stopped(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT / 'tools'))
    import harnesses
    monkeypatch.setattr(harnesses, 'TIMEOUT_S', 1)
    monkeypatch.setattr(harnesses, 'FAILED_RUNS', tmp_path / 'failed')
    monkeypatch.setattr(harnesses, 'NODE_REPORTS', tmp_path / 'failed' / 'node_reports')
    real_stop = harnesses.stop

    def slow_stop(proc):        # stop()'s own wait for the tree, after the kill, made long
        real_stop(proc)
        time.sleep(2)

    monkeypatch.setattr(harnesses, 'stop', slow_stop)
    results = []
    harnesses.run('sleeper', [sys.executable, '-c', 'import time; time.sleep(60)'], dict(os.environ), results)
    [(label, passed, note)] = results
    assert (label, passed) == ('sleeper', False)
    assert note.startswith('stopped after '), note
    [kept] = (tmp_path / 'failed').glob('*-sleeper-*.txt')
    assert kept.read_text(encoding='utf-8').startswith('sleeper: exit timeout'), kept.read_text(encoding='utf-8')

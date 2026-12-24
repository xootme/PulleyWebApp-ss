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


# The msi gate of 2026-12-24: parity_ui waited 60 s on the drive picture's load event, which a
# picture that has already failed never sends, and nothing said what had become of it.
IMG = r"""
const im = Object.assign(new EventTarget(), { complete: false, naturalWidth: 0, currentSrc: '', src: 'http://127.0.0.1:1/api/preview?teeth=20' });
globalThis.document = { getElementById: id => id === 'preview-img' ? im : null };
const ask = () => S.within(eval(S.pictureState('preview-img')), 1000, 'still waiting')
  .then(p => p.ok ? 'in' : S.pictureFailure(p.src), e => e.message);
const say = p => p.then(v => console.log(JSON.stringify(v)));
"""
FAILED = 'the picture did not load: http://127.0.0.1:1/api/preview?teeth=20'


@needs_node
def test_a_picture_that_has_failed_is_told_at_once(tmp_path):
    got, _ = node(IMG + "im.complete = true; say(ask());", tmp_path)
    assert got == FAILED


@needs_node
def test_a_picture_that_fails_while_waited_on_is_told(tmp_path):
    got, _ = node(IMG + "say(ask()); setTimeout(() => im.dispatchEvent(new Event('error')), 50);", tmp_path)
    assert got == FAILED


@needs_node
def test_a_picture_that_comes_is_in_though_the_page_sets_onload_again(tmp_path):
    got, _ = node(IMG + "say(ask()); im.onload = () => {}; setTimeout(() => {\n"
                  "  if (im.onload) im.onload(); im.dispatchEvent(new Event('load')); }, 50);", tmp_path)
    assert got == 'in'
    got, _ = node(IMG + "im.complete = true; im.naturalWidth = 1000; say(ask());", tmp_path)
    assert got == 'in'


@needs_node
def test_the_report_says_what_became_of_each_picture(tmp_path):
    log = tmp_path / 'server.log'
    long = 'a=' + 'x' * 600
    log.write_text(f'[12:26:54] "GET /api/preview?{long} HTTP/1.1" 200 -\n'
                   + '[12:26:55] "GET /api/preview-stl?a=1 HTTP/1.1" 200 -\n'
                   + '[12:27:12] "GET /api/_boot_id HTTP/1.1" 200 -\n' * 40, encoding='utf-8')
    got, _ = node(f"""
const t = S.pictureTracker(() => 0);
const ev = (method, params) => t.event({{ method, params }});
for (const [id, u] of [['1', 'preview?{long}'], ['2', 'belt-preview?b=1'], ['3', 'preview?c=1'], ['4', 'preview-stl?d=1']])
  ev('Network.requestWillBeSent', {{ requestId: id, request: {{ url: 'http://h/api/' + u }} }});
ev('Network.responseReceived', {{ requestId: '1', response: {{ status: 200 }} }});
ev('Network.loadingFinished', {{ requestId: '1' }});
ev('Network.loadingFailed', {{ requestId: '2', errorText: 'net::ERR_CONNECTION_RESET' }});
console.log(JSON.stringify([t.lines(), S.pictureReport(t, {json.dumps(str(log))})]));
""", tmp_path)
    lines, report = got
    at = lines[0][:8]                        # 0 ms on this machine's clock
    assert lines == [f'{at} http://h/api/preview?…: answer 200 begun, finished at {at}',
                     f'{at} http://h/api/belt-preview?…: FAILED net::ERR_CONNECTION_RESET at {at}',
                     f'{at} http://h/api/preview?…: no answer yet']
    assert "the dev server's last 1 lines about pictures:" in report
    assert '[12:26:54] "GET /api/preview?… HTTP/1.1" 200 -' in report
    assert '_boot_id' not in report and 'preview-stl' not in report


def test_parity_ui_asks_for_the_picture_that_way():
    src = PARITY.read_text(encoding='utf-8').replace('\r\n', '\n')
    assert '.onload' not in src
    assert "const drawn = await js(pictureState('preview-img'));" in src
    assert 'drawn.ok ? tints : pictureFailure(drawn.src));' in src
    assert '    pictures.event(m);\n' in src and "await send('Network.enable');" in src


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

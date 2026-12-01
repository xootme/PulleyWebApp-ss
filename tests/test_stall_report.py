"""roundtrip_ui's report when a page never settles (tests/browser/lib/stall_report.js; the owner,
2026-11-30, "pulley night diag b"): the night of 2026-11-27 failed with only the page's own waits,
"{startUp:true, fetches:[/api/account,/api/splines]}", and nothing said whether the server or the
browser held them. The failure now also names each request the browser still has out, its age
and whether its answer began, and quotes the dev server's last log lines, which
tools/harnesses.py points each harness at. Test tooling only: the wait still fails."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / 'tests' / 'browser' / 'lib' / 'stall_report.js'
NODE = shutil.which('node')
needs_node = pytest.mark.skipif(not NODE, reason='needs Node (the browser harnesses\' runtime)')


def node(script, tmp_path, env=None):
    run = tmp_path / 'run.js'
    run.write_text(f'const S = require({json.dumps(str(MODULE))});\n' + script, encoding='utf-8')
    env = {k: v for k, v in os.environ.items() if k != 'HARNESS_SERVER_LOG'} | (env or {})
    out = subprocess.run([NODE, str(run)], capture_output=True, text=True, encoding='utf-8', timeout=60, env=env)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


TRACK = r"""
let clock = 1000;
const t = S.requestTracker(() => clock);
const ev = (method, params) => t.event({ method, params });
ev('Network.requestWillBeSent', { requestId: 'a', type: 'Fetch', request: { method: 'GET', url: 'http://h/api/account' } });
ev('Network.requestWillBeSent', { requestId: 'b', type: 'Fetch', request: { method: 'GET', url: 'http://h/api/splines' } });
ev('Network.requestWillBeSent', { requestId: 'c', type: 'Script', request: { method: 'GET', url: 'http://h/static/x.js' } });
ev('Network.requestWillBeSent', { requestId: 'd', type: 'Fetch', request: { method: 'POST', url: 'http://h/api/gone' } });
t.event({ id: 7, result: {} });                                  // a command's answer, not an event
clock = 3000;
ev('Network.responseReceived', { requestId: 'b', response: { status: 200 } });
ev('Network.dataReceived', { requestId: 'b', dataLength: 100 });
ev('Network.dataReceived', { requestId: 'b', dataLength: 23 });
ev('Network.loadingFinished', { requestId: 'c' });
ev('Network.loadingFailed', { requestId: 'd' });
clock = 2000;   // a redirect: the same id again keeps its first send
ev('Network.requestWillBeSent', { requestId: 'a', type: 'Fetch', request: { method: 'GET', url: 'http://h/api/account2' } });
console.log(JSON.stringify(t.pending(61000)));
"""


@needs_node
def test_the_tracker_keeps_the_requests_still_out_with_their_ages(tmp_path):
    assert node(TRACK, tmp_path) == [
        {'method': 'GET', 'url': 'http://h/api/account2', 'type': 'Fetch', 'ageS': 60,
         'answeredS': None, 'status': None, 'bytes': 0},
        {'method': 'GET', 'url': 'http://h/api/splines', 'type': 'Fetch', 'ageS': 60,
         'answeredS': 58, 'status': 200, 'bytes': 123},
    ]


STALL = r"""
let clock = 0, slept = 0;
const asked = [];
const js = async expr => { asked.push(expr); return expr === S.WAITS ? { startUp: true, fetches: ['/api/account'] } : false; };
const sleep = async ms => { slept++; clock += ms; };
const tracker = S.requestTracker(() => clock);
tracker.event({ method: 'Network.requestWillBeSent',
                params: { requestId: '1', type: 'Fetch', request: { method: 'GET', url: 'http://h/api/account' } } });
(async () => {
  let msg = null;
  try { await S.settle({ js, sleep, what: '/', ms: 3000, tracker, now: () => clock, ...(process.env.ARGS ? JSON.parse(process.env.ARGS) : {}) }); }
  catch (e) { msg = e.message; }
  console.log(JSON.stringify({ msg, slept, idleAsked: asked.filter(a => a === S.IDLE).length }));
})();
"""


@needs_node
def test_a_page_that_never_settles_fails_with_the_requests_out_and_the_servers_log(tmp_path):
    log = tmp_path / 'server.log'
    log.write_text(''.join(f'127.0.0.1 - - [27/Nov/2026 23:41:{i:02d}] "GET /line{i} HTTP/1.1" 200 -\n'
                           for i in range(40)), encoding='utf-8')
    got = node(STALL, tmp_path, {'HARNESS_SERVER_LOG': str(log)})
    lines = got['msg'].splitlines()
    # the wait is the same: it asked until the time ran out, then failed with the page's waits
    assert got['slept'] == 20 and got['idleAsked'] == 20
    assert lines[0] == 'the page never settled in 3 s (/); it waits on {"startUp":true,"fetches":["/api/account"]}'
    assert lines[1].startswith('at ') and "this machine's clock" in lines[1]
    assert lines[2] == 'requests the browser still has out (1):'
    assert lines[3] == '  GET http://h/api/account [Fetch] sent 3.0 s ago, no answer yet'
    assert lines[4] == f"the dev server's log, last 30 lines ({log}):"
    assert lines[5].endswith('"GET /line10 HTTP/1.1" 200 -') and lines[-1].endswith('"GET /line39 HTTP/1.1" 200 -')
    assert len(lines) == 5 + 30


@needs_node
def test_without_a_log_or_tracker_the_report_says_so(tmp_path):
    got = node(STALL, tmp_path, {'ARGS': json.dumps({'tracker': None})})
    assert "the dev server's log: not given (HARNESS_SERVER_LOG is not set)" in got['msg']
    assert 'requests the browser still has out: not tracked' in got['msg']
    got = node(STALL, tmp_path, {'HARNESS_SERVER_LOG': str(tmp_path / 'missing.log')})
    assert "the dev server's log: unreadable (ENOENT)" in got['msg']


@needs_node
def test_an_idle_page_settles_at_once(tmp_path):
    got = node(r"""
const js = async expr => expr === S.IDLE;
(async () => { await S.settle({ js, sleep: async () => { throw new Error('slept'); }, what: '/' });
               console.log(JSON.stringify('ok')); })();
""", tmp_path)
    assert got == 'ok'


def test_roundtrip_ui_waits_through_the_report():
    src = (ROOT / 'tests' / 'browser' / 'roundtrip_ui.js').read_text(encoding='utf-8')
    assert "const { requestTracker, settle } = require('./lib/stall_report');" in src
    assert '    requests.event(m);\n' in src.replace('\r\n', '\n')         # every CDP message
    assert "await send('Network.enable'" in src
    assert 'const settled = (what, ms = 60000) => settle({ js, sleep, what, ms, tracker: requests });' in src
    assert 'throw new Error(`the page never settled' not in src         # the one wait is the module's


def _harnesses(monkeypatch):
    sys.path.insert(0, str(ROOT / 'tools'))
    import harnesses
    ran = []
    monkeypatch.setattr(harnesses, 'run', lambda label, cmd, env, results: ran.append((label, env)))
    return harnesses, ran


@pytest.mark.parametrize('name', ['roundtrip_ui', 'tokens_off'])
def test_a_lane_harness_is_told_its_servers_log(monkeypatch, tmp_path, name):
    harnesses, ran = _harnesses(monkeypatch)
    harnesses.harness(name, 'http://127.0.0.1:1', tmp_path, {'X': '1'}, [], label=name)
    [(_, env)] = ran
    assert env['HARNESS_SERVER_LOG'] == str(tmp_path / 'server.log') == str(harnesses.server_log(tmp_path))
    assert env['X'] == '1'


def test_a_harness_on_its_own_server_is_told_that_servers_log(monkeypatch, tmp_path):
    harnesses, ran = _harnesses(monkeypatch)
    started = []
    monkeypatch.setattr(harnesses, 'start_server', lambda folder, env, extra=None: (started.append(folder), (None, 'http://x'))[1])
    monkeypatch.setattr(harnesses, 'stop', lambda proc: None)
    harnesses.harness('tokens_ui', 'http://127.0.0.1:1', tmp_path, {}, [])
    [(_, env)] = ran
    assert env['HARNESS_SERVER_LOG'] == str(harnesses.server_log(started[0])) != str(tmp_path / 'server.log')


def test_the_module_reaches_roundtrip_ui():
    sys.path.insert(0, str(ROOT / 'tools'))
    import affected
    assert affected.harnesses_for(['tests/browser/lib/stall_report.js']) == ['roundtrip_ui']

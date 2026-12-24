"""STEP files are made in the web process (exporters/step_worker_ss.run; review part 2, 2026-12-23).

A new Python for each file spent 1 to 2 s loading libraries. What it also gave must stay: a hung or
crashed small_step is one failed download and not the worker's end, one time limit covers the
whole file, two builds at once don't mix, and a build leaves nothing behind."""
import gc
import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc

import pytest

import app as A
from exporters import step_worker_ss as W

ONE = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'bore': '8', 'belt_height': '10'}
DRIVE = {**ONE, 'p2_teeth': '40', 'p2_bore': '8', 'center_distance': '150', 'dual': 'true'}
FLANGE = {**ONE, 'flange_enabled': '1', 'flange_3dprint': '1'}
JOBS = [('/download/step', ONE), ('/download/assembly-step', DRIVE), ('/download/all-step', DRIVE),
        ('/download/belt-step', DRIVE), ('/download/flange-step', FLANGE)]
needs_ss = pytest.mark.skipif(not os.path.isfile(A._SS_BIN), reason='no small_step')


def _python(code):
    return [sys.executable, '-c', code]


@pytest.fixture
def client():
    A.app.config['TESTING'] = True
    with A.app.test_client() as c:
        yield c


def _job(q):
    return dict(A._step_kw_of(q, ''), export_type='pulley')


@needs_ss
@pytest.mark.parametrize('path,q', JOBS, ids=[p for p, _ in JOBS])
def test_no_new_python_is_started(monkeypatch, client, path, q):
    ran, real = [], subprocess.run
    monkeypatch.setattr(subprocess, 'run', lambda cmd, *a, **k: ran.append(os.path.basename(str(cmd[0])).lower())
                        or real(cmd, *a, **k))
    r = client.get(path, query_string=q)
    assert r.status_code == 200 and r.data.startswith(b'ISO-10303-21;'), r.data[:300]
    assert ran and all(n.startswith('small_step') for n in ran), ran


@needs_ss
def test_by_hand_it_makes_the_same_bytes():
    kw = _job(ONE)
    out = subprocess.run([sys.executable, W.__file__, '-'], input=json.dumps(kw).encode(), capture_output=True,
                         env=dict(os.environ, SMALL_STEP_BIN=A._SS_BIN))
    assert out.returncode == 0, out.stderr[-500:]
    assert out.stdout.replace(b'\r\n', b'\n') == A._run_ss_worker(kw).replace(b'\r\n', b'\n')


@needs_ss
def test_a_hung_small_step_is_stopped_and_the_next_file_works(monkeypatch, client):
    with monkeypatch.context() as m:
        m.setattr(W, '_build', lambda params, ss: W._run_cmd(_python('import time; time.sleep(8)')))
        t = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired, match='^Something went wrong'):
            A._run_ss_worker(_job(ONE), timeout=1)
        assert time.monotonic() - t < 5
    assert client.get('/download/step', query_string=ONE).status_code == 200


@needs_ss
def test_the_limit_is_over_the_whole_file(monkeypatch):
    """Parts that each fit the limit don't get it again and again."""
    done = []

    def parts(params, ss):
        for _ in range(8):
            W._run_cmd(_python('import time; time.sleep(0.6)'))
            done.append(1)
        return b''
    monkeypatch.setattr(W, '_build', parts)
    with pytest.raises(subprocess.TimeoutExpired):
        W.run({}, A._SS_BIN, timeout=2)
    assert 0 <= len(done) < 4


@needs_ss
def test_assemble_gets_the_time_that_is_left(monkeypatch):
    from exporters import assembly
    got = {}

    def assemble(m, make, exe, timeout=120):
        got.update(timeout=timeout, parts=[make(p['make'], None) for p in m['parts']])
        return b'STEP'
    monkeypatch.setattr(assembly.asm, 'assemble_step', assemble)
    m = {'name': 'd', 'parts': [{'name': n, 'make': {'kind': n}} for n in ('a', 'b')]}
    assert assembly.assemble_step(m, lambda mk: mk['kind'].encode(), A._SS_BIN, left=lambda: 7.5) == b'STEP'
    assert got == {'timeout': 7.5, 'parts': [b'a', b'b']}


@needs_ss
@pytest.mark.parametrize('code,said', [("import sys; sys.stderr.write('the lobe is past the flange'); sys.exit(3)",
                                        'the lobe is past the flange'),
                                       ('import os; os._exit(9)', 'stopped without a word (exit 9)')],
                         ids=['refused', 'crashed'])
def test_a_refusal_or_crash_is_an_error_not_the_workers_end(monkeypatch, client, caplog, code, said):
    with monkeypatch.context() as m:
        m.setattr(W, '_build', lambda params, ss: W._run_cmd(_python(code)))
        r = client.get('/download/step', query_string=ONE)       # a SystemExit would come out here
        assert r.status_code == 400 and said in caplog.text
        assert r.get_json()['error'] == ('STEP error: ' + said if 'lobe' in said else A.STEP_FAULT)
    assert client.get('/download/step', query_string=ONE).status_code == 200


def test_no_small_step_is_an_error(monkeypatch, tmp_path):
    monkeypatch.setattr(W.os.path, 'isfile', lambda p: False)
    with pytest.raises(W.Failed, match='binary not found'):
        W.run({}, str(tmp_path / 'none'))


@needs_ss
def test_two_builds_keep_their_own_limits(monkeypatch):
    """A short build beside a long one: each has the limit it was given."""
    left, both = {}, threading.Barrier(2, timeout=20)

    def look(params, ss):
        both.wait()
        left[params['n']] = W._left()
        both.wait()
        return b''
    monkeypatch.setattr(W, '_build', look)
    ts = [threading.Thread(target=W.run, args=({'n': n}, A._SS_BIN, n)) for n in (30, 90)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert 20 < left[30] <= 30 and 80 < left[90] <= 90, left


@needs_ss
def test_two_builds_at_once_give_their_own_files():
    flange = dict(family='HTD', pitch='5M', num_teeth=20, bore_mm=8.0, export_type='flange')
    jobs = [_job(ONE), _job({**ONE, 'teeth': '33'}), flange]
    alone = [A._run_ss_worker(j) for j in jobs]
    got, out = {}, sys.stdout

    def go(i):
        got[i] = [A._run_ss_worker(jobs[i]) for _ in range(3)]
    ts = [threading.Thread(target=go, args=(i,)) for i in range(len(jobs))]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert len(set(alone)) == 3 and all(b == alone[i] for i in got for b in got[i]) and len(got) == 3
    assert sys.stdout is out


@needs_ss
def test_a_build_keeps_nothing():
    job = _job(ONE)
    size = len(A._run_ss_worker(job))
    A._run_ss_worker(job)
    gc.collect()
    tracemalloc.start()
    try:
        A._run_ss_worker(job)
        gc.collect()
        before = tracemalloc.get_traced_memory()[0]
        for _ in range(6):
            A._run_ss_worker(job)
        gc.collect()
        grown = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert grown < size, f'{grown} bytes kept over 6 builds of {size}'


@needs_ss
def test_the_settings_are_not_changed():
    kw = _job(ONE)
    was = json.dumps(kw, sort_keys=True)
    A._run_ss_worker(kw)
    assert json.dumps(kw, sort_keys=True) == was


def _broken(params, ss):
    return params['no_such_setting']


def _slow(params, ss):
    raise subprocess.TimeoutExpired(['C:/secret/small_step.exe', '/tmp/x.dxf'], 109.9)


@pytest.fixture
def rows(monkeypatch):
    kept = []
    monkeypatch.setattr(A.DownloadFailures, 'add', lambda self, **kw: kept.append(kw))
    return kept


@needs_ss
@pytest.mark.parametrize('build,cause', [(_broken, "KeyError: 'no_such_setting'"), (_slow, 'TimeoutExpired')],
                         ids=['unforeseen', 'too long'])
@pytest.mark.parametrize('route', ['link', 'drive', 'job'])
def test_the_user_reads_a_sentence_and_we_get_the_cause(monkeypatch, client, caplog, rows, build, cause, route):
    """The owner's "error text yes" (2026-12-24): the sentence alone, no "STEP error: " before it; the log
    and the failure row have the traceback, so "we've recorded the problem" is true."""
    monkeypatch.setenv('PULLEY_TESTING', '1')                 # a job runs in its request
    monkeypatch.setattr(W, '_build', build)
    if route == 'job':
        r = client.post('/api/download/step-async', json=dict(ONE))
        said = client.get(r.get_json()['status_url']).get_json()['error']
    else:
        path, q = ('/download/step', ONE) if route == 'link' else ('/download/assembly-step', DRIVE)
        r = client.get(path, query_string=q)
        assert r.status_code == 400
        said = r.get_json()['error']
    assert said == A.STEP_FAULT == "Something went wrong while making this STEP file. We've recorded the problem."
    [row] = rows
    assert row['error'].startswith(A.STEP_FAULT) and cause in row['error']
    assert row['error'].count('Traceback (most recent call last)') >= 1
    assert 'Traceback' in caplog.text and cause in caplog.text
    # the next failure is its own: no old traceback comes with it
    assert A._with_step_trace(A.STEP_FAULT) == A.STEP_FAULT


OTHERS = [('/download/belt-step', DRIVE, 'Belt STEP'), ('/download/flange-step', FLANGE, 'Flange STEP'),
          ('/download/all-step', DRIVE, 'All-parts STEP')]


@needs_ss
@pytest.mark.parametrize('path,q,name', OTHERS, ids=[p for p, _, _ in OTHERS])
def test_belt_flange_and_all_parts(monkeypatch, client, rows, path, q, name):
    """The same sentence for an unforeseen error; a time-out keeps the message these three had."""
    monkeypatch.setattr(W, '_build', _broken)
    assert client.get(path, query_string=q).get_json()['error'] == A.STEP_FAULT
    monkeypatch.setattr(W, '_build', _slow)
    said = client.get(path, query_string=q).get_json()['error']
    assert said.startswith(name) and said.endswith('failed. The error has been logged.')
    assert len(rows) == 2


@pytest.mark.parametrize('said,stderr,words', [
    (True, 'small_step took longer', False), (False, 'the lobe is past the flange', True), (False, 'exit -9', False)],
    ids=['too long', 'refused', 'crashed'])
def test_what_assemble_says(monkeypatch, said, stderr, words):
    """The drive's assemble step raises errors of its own kind: only a refusal's words reach the user."""
    from cct_common.assembly_step import AssembleError

    def build(params, ss):
        if not said:
            raise AssembleError(f'the assembly: {stderr}')
        try:
            raise subprocess.TimeoutExpired('small_step', 3)
        except subprocess.TimeoutExpired:
            raise AssembleError(f'the assembly: {stderr}') from None
    monkeypatch.setattr(W, 'run', lambda params, ss, timeout: build(params, ss))
    with pytest.raises((RuntimeError, subprocess.TimeoutExpired)) as e:
        A._run_ss_worker({})
    assert str(e.value) == (f'the assembly: {stderr}' if words else A.STEP_FAULT)
    assert isinstance(e.value, A.StepTimeout) is said


KEYS = {'accessKey': 'ACCESS-9f3', 'secretKey': 'SECRET-77a', 'documentId': 'doc-1', 'workspaceId': 'ws-1',
        'qs': 'family=HTD&pitch=5M&teeth=20&bore=8&belt_height=10'}


@needs_ss
@pytest.mark.parametrize('why', ['our fault', 'their answer'])
def test_a_failed_onshape_import_has_a_row_without_the_keys(monkeypatch, client, rows, why):
    import requests
    if why == 'our fault':
        monkeypatch.setattr(W, '_build', _broken)
    answer = type('R', (), {'ok': False, 'status_code': 401, 'text': 'bad key ACCESS-9f3'})()
    monkeypatch.setattr(requests, 'post', lambda *a, **k: answer)
    r = client.post('/api/onshape/import', json=KEYS)
    said = r.get_json()['error']
    assert (r.status_code, said) == ((500, A.STEP_FAULT) if why == 'our fault' else (400, 'OnShape 401: bad key ACCESS-9f3'))
    [row] = rows
    assert row['route'] == '/api/onshape/import' and row['status'] == r.status_code and row['params']['teeth'] == '20'
    assert ("KeyError: 'no_such_setting'" if why == 'our fault' else 'OnShape 401') in row['error']
    assert not [v for v in (KEYS['accessKey'], KEYS['secretKey'], 'doc-1', 'ws-1') if v in str(row)]


def test_a_long_traceback_keeps_its_end():
    from cct_common.download_failures import MAX_ERROR_CHARS
    trace = 'Traceback (most recent call last):\n' + '  File "a.py", line 1, in a\n' * 200 + "KeyError: 'where it broke'"
    A._step_fault.said, A._step_fault.trace = A.STEP_FAULT, trace
    row = A._with_step_trace(A.STEP_FAULT)
    assert len(row) <= MAX_ERROR_CHARS and row.startswith(A.STEP_FAULT) and row.endswith("'where it broke'")

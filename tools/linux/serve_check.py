"""serve_check.py: tools/linux_check.py's Linux side. Two copies of the app under the gunicorn settings
production uses, 4 workers on 2 CPUs, asked for the same STEP files. argv: the folder that holds old/ and
new/, then the parts to run (bytes, errors, memory). Prints "differences: N" last. Needs no app import."""
import atexit
import collections
import glob
import hashlib
import http.client
import os
import re
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse

D = os.path.abspath(sys.argv[1])
VERSIONS = ('old', 'new')
PORT, LIVE = {}, []
BAD = [0]
ONE = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'bore': '8', 'belt_height': '10'}
DRIVE = {**ONE, 'p2_teeth': '40', 'p2_bore': '8', 'center_distance': '150', 'dual': 'true'}
BIG = {**DRIVE, 'teeth': '60', 'p2_teeth': '160', 'center_distance': '420'}
SPOKED = {**ONE, 'teeth': '60', 'spokes_enabled': '1', 'spokes_count': '5', 'spokes_width': '6',
          'spokes_rim_depth': '6', 'spokes_hub_od': '24', 'hub_od': '24', 'hub_height': '8'}
SPLINE = {**ONE, 'teeth': '40', 'bore_shape': 'spline', 'spline_type': 'involute', 'spline_m': '1.5',
          'spline_z': '16', 'spline_pa': '30'}
FLANGED = {**ONE, 'flange_enabled': '1', 'flange_3dprint': '1'}
FILES = [('one', '/download/step', ONE), ('drive', '/download/assembly-step', DRIVE),
         ('all', '/download/all-step', DRIVE), ('belt', '/download/belt-step', DRIVE),
         ('flange', '/download/flange-step', FLANGED), ('spoked', '/download/step', SPOKED),
         ('spline', '/download/step', SPLINE), ('big', '/download/assembly-step', BIG),
         ('wide', '/download/assembly-step', {**DRIVE, 'clearance_height': '6'})]     # pulleys wider than the belt
FAKE = '''#!/bin/sh
case "$1" in --version|--help) exec "%s" "$@";; esac
case "$(cat %s)" in
  refuse) echo "Error: nut_lobe_past_flange_flat: the lobe is past the flange" >&2; exit 3;;
  crash) kill -9 $$;; quiet) exit 9;; hang) exec sleep 200;;
esac
'''


def ask(v, path, q=None, limit=130):
    c, t = http.client.HTTPConnection('127.0.0.1', PORT[v], timeout=limit), time.perf_counter()
    c.request('GET', path + ('?' + urllib.parse.urlencode(q) if q else ''))
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body, time.perf_counter() - t


def tree(pid) -> list:
    kids = collections.defaultdict(list)
    for f in glob.glob('/proc/[0-9]*/stat'):
        try:
            kids[int(open(f).read().rsplit(')', 1)[1].split()[1])].append(int(f.split('/')[2]))
        except OSError:
            continue
    out = [pid]
    for p in out:
        out += kids[p]
    return out


def used_mb(pid) -> float:
    total = 0
    for p in tree(pid):
        try:
            total += int(re.search(r'^Pss:\s+(\d+)', open(f'/proc/{p}/smaps_rollup').read(), re.M)[1])
        except (OSError, TypeError):
            pass
    return total / 1024


def start(v, small_step=None):
    env = {k: x for k, x in os.environ.items() if k not in ('DATABASE_URL', 'TOKENS_ENABLED')}
    logs = f'{D}/logs_{v}'
    os.makedirs(logs, exist_ok=True)
    env.update(WEB_CONCURRENCY='4', QUEUE_DISABLED='1', PULLEY_LOG_DIR=logs, PYTHONDONTWRITEBYTECODE='1',
               SMALL_STEP_BIN=small_step or f'{D}/{v}/bin/small_step_linux')
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        PORT[v] = s.getsockname()[1]
    p = subprocess.Popen(['taskset', '-c', '0,1', sys.executable, '-m', 'gunicorn', 'app:app', '--config', 'gunicorn.conf.py',
                          '--bind', f'127.0.0.1:{PORT[v]}'], cwd=f'{D}/{v}', env=env,
                         stdout=open(f'{D}/{v}.log', 'ab'), stderr=subprocess.STDOUT)
    LIVE.append(p)
    for _ in range(600):
        if p.poll() is not None:
            raise SystemExit(f'the {v} server ended:\n' + open(f'{D}/{v}.log').read()[-1500:])
        try:
            if ask(v, '/')[0] == 200:
                return p
        except OSError:
            time.sleep(.1)
    raise SystemExit(f'the {v} server did not answer in 60 s')


def stop():
    for p in LIVE:
        for pid in reversed(tree(p.pid)) if p.poll() is None else ():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    for p in LIVE:
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()
    LIVE.clear()


def together(jobs) -> list:
    """Every (version, path, query) at once; the answers in order."""
    out = [None] * len(jobs)

    def one(i, job):
        out[i] = ask(*job)
    threads = [threading.Thread(target=one, args=(i, j)) for i, j in enumerate(jobs)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return out


def bytes_():
    for v in VERSIONS:
        start(v)
    for name, path, q in FILES:
        got = {v: [] for v in VERSIONS}
        for i in range(3):
            for v in VERSIONS[::-1] if i % 2 else VERSIONS:
                got[v].append(ask(v, path, q))
        kinds = {hashlib.sha256(b).hexdigest() for v in VERSIONS for _, b, _ in got[v]}
        ok = len(kinds) == 1 and all(c == 200 for v in VERSIONS for c, _, _ in got[v])
        BAD[0] += not ok
        print(f"{name:8}{'same bytes' if ok else 'DIFFERENT'}  {len(got['new'][0][1])} bytes, "
              + ' -> '.join(f'{statistics.median(t for _, _, t in got[v]) * 1000:.0f}' for v in VERSIONS) + ' ms', flush=True)
    stop()


def errors():
    """small_step replaced by one that refuses, crashes, ends silently or hangs: what the user is sent.
    A refusal must read the same; what else changed is printed, to be read against what was approved."""
    fake, mode = f'{D}/fake_small_step', f'{D}/fake_mode'
    with open(fake, 'w', newline='\n') as f:
        f.write(FAKE % (f'{D}/new/bin/small_step_linux', mode))    # the newer version: each page takes at least its own
    os.chmod(fake, 0o755)
    for v in VERSIONS:
        start(v, fake)
    for m in ('refuse', 'crash', 'quiet', 'hang'):
        with open(mode, 'w') as f:
            f.write(m)
        for name, path, q in FILES[:1] if m == 'hang' else FILES[:5]:
            old, new = together([(v, path, q) for v in VERSIONS])
            same = old[:2] == new[:2]
            BAD[0] += m == 'refuse' and not same or new[0] == 200
            print(f'{m} {path}: ' + ('same answer' if same else f'\n   old {old[0]} {old[1][:300]!r}\n   new {new[0]} {new[1][:300]!r}'),
                  f'({old[2]:.1f} -> {new[2]:.1f} s)', flush=True)
    stop()


def memory():
    """The servers' memory after each 32 large drives: a figure that keeps growing is a leak."""
    for v in VERSIONS:
        p, after = start(v), []
        for _ in range(5):
            for _ in range(8):
                together([(v, '/download/assembly-step', BIG)] * 4)
            after.append(round(used_mb(p.pid)))
        print(f'memory {v}: {after} MB after each 32 large STEPs', flush=True)
        stop()


if __name__ == '__main__':
    atexit.register(stop)
    for part in sys.argv[2:] or ('bytes', 'errors'):
        print('==', part, flush=True)
        {'bytes': bytes_, 'errors': errors, 'memory': memory}[part]()
    print('differences:', BAD[0])
    sys.exit(bool(BAD[0]))

"""The log line that says where a server start went (app._say_start, 2026-12-23)."""
import os
import subprocess
import sys
from pathlib import Path

import app as A

ROOT = Path(__file__).resolve().parents[1]


def test_the_start_line_says_where_the_time_went(monkeypatch):
    monkeypatch.setattr(A, '_STARTED', [102.0, 105.5, 109.0])
    assert A._say_start(100.0) == ('pulley start: 2.0 s to app.py, 3.5 s our code, '
                                   '3.5 s accounts and database, 9.0 s in all')


def test_a_start_puts_its_times_in_order():
    """A fresh start marks its three moments, and says nothing outside Cloud Run."""
    env = {k: v for k, v in os.environ.items() if k != 'K_SERVICE'}
    r = subprocess.run([sys.executable, '-c', 'import app; print(app._STARTED)'], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]
    marks = eval(r.stdout.strip().splitlines()[-1])
    assert len(marks) == 3 and marks == sorted(marks)
    assert 'pulley start' not in r.stderr

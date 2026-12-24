"""gate.py: the whole gate for the work in this tree, in one plain command that any test host can run:

    cct.py test --from PulleyWebApp --label "gate" [--where msi --send <this folder>] --
        C:/Users/cmyer/Documents/PulleyWebApp-ss/.venv312/Scripts/python.exe tools/gate.py --base <commit>

The parts, one after another, ending at the first that fails:
  1. every test file that anything changed since --base reaches, by import or by name, whatever the
     test record says has passed before (suite.py --affected leaves those out);
  2. every control that is new or changed since --base, by name;
  3. the controls unfiltered: those whose check changed, and the stale ones;
  4. every browser harness.
It stops before part 1 when small_step isn't the pinned one, OpenCASCADE or node is missing, or a
control's text isn't in its file exactly once; and after a part that ran nothing, skipped a STEP
test, missed a control or didn't run each named one. The tree is hashed before and after.

--plan prints what would run and stops. Exit 0 only with "GATE PASSED". The Linux check needs WSL
and is a run of its own (tools/linux_check.py)."""
import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'tools')]
import affected  # noqa: E402  (cct_common.testing.affected with the pulley's rules)

BREAKS_FILE = 'tools/neg_controls.py'


def git(*args) -> str:
    r = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise SystemExit(f"gate: git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def breaks(source: str) -> dict:
    """The controls of one version of neg_controls.py: its plain assignments only, nothing imported."""
    plain = [n for n in ast.parse(source).body if isinstance(n, ast.Assign)]
    space: dict = {}
    exec(compile(ast.Module(body=plain, type_ignores=[]), BREAKS_FILE, 'exec'), space)
    return space['BREAKS']


def changed_controls(old: dict, new: dict) -> list:
    return [name for name, entry in new.items() if old.get(name) != entry]


def loose_anchors(controls: dict, root=ROOT) -> list:
    """(how often, name, file) of each control whose text isn't in its file exactly once."""
    text, out = {}, []
    for name, (path, old, *_) in controls.items():
        if path not in text:
            p = Path(root) / path
            text[path] = p.read_bytes().decode('utf-8').replace('\r\n', '\n') if p.is_file() else ''
        n = text[path].count(old.replace('\r\n', '\n'))
        if n != 1:
            out.append((n, name, path))
    return out


def tests_for(changed, snap=None) -> list:
    """Every test file the changed files reach: all of them for what reaches everything."""
    tests, changed = affected.all_tests(), set(changed)
    if changed & set(affected.EVERYTHING):
        return tests
    graph = affected.import_graph(snap or affected.snapshot())
    named, loose = affected.naming(sorted(changed))
    if loose:
        return tests
    return [t for t in tests if t in changed or t in named or affected.reached(t, graph) & changed]


def tree_hash() -> str:
    return hashlib.sha256(json.dumps(affected.snapshot(), sort_keys=True).encode()).hexdigest()[:16]


def missing_tools() -> list:
    from exporters import small_step_pin as pin
    out, exe = [], Path(os.environ.get('SMALL_STEP_BIN') or pin.EXE)
    if not exe.is_file():
        out.append(f'small_step isn\'t at {exe}')
    elif hashlib.sha256(exe.read_bytes()).hexdigest() != pin.SHA256:
        out.append(f'{exe} is not the pinned small_step {pin.VERSION}')
    occ = os.environ.get('CCT_OCC_PYTHON') or sys.executable
    if subprocess.run([occ, '-c', 'import OCP'], capture_output=True).returncode:
        out.append(f'OpenCASCADE (OCP) is not in {occ}')
    if not shutil.which('node'):
        out.append('node is not on the PATH')
    return out


def test_faults(text: str) -> list:
    """What a finished test run must not say, exit 0 or not."""
    m = re.search(r'(\d+) passed', text)
    out = [] if m and int(m[1]) else ['no test passed']
    skipped = [ln for ln in text.splitlines() if ln.startswith('SKIPPED') and re.search('small_step|OCP|OpenCASCADE', ln)]
    return out + [f'a STEP test was skipped: {ln[:160]}' for ln in skipped[:3]]


def control_faults(text: str, named=()) -> list:
    out = [] if re.search(r'^missed: none', text, re.M) else ['not "missed: none"']
    caught = re.findall(r'^caught  (.+?)  \(', text, re.M)
    return out + [f'not run: {n}' for n in named if n not in caught]


def run(label: str, cmd: list, faults) -> list:
    print(f'\n=== {time.strftime("%H:%M")} {label}', flush=True)
    start, lines = time.monotonic(), []
    p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding='utf-8', errors='replace', env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    for line in p.stdout:
        lines.append(line)
        print(line, end='', flush=True)
    code, text = p.wait(), ''.join(lines)
    bad = ([f'exit {code}'] if code else []) + faults(text)
    scope = [ln[8:].split(' (')[0] for ln in lines if ln.startswith('SCOPE')]
    print(f"=== {time.strftime('%H:%M')} {label}: {'FAILED: ' + '; '.join(bad) if bad else 'passed'} "
          f"({(time.monotonic() - start) / 60:.1f} min){'; SCOPE: ' + ', '.join(scope) if scope else ''}", flush=True)
    return bad


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--base', required=True, help='the commit this work is compared with')
    ap.add_argument('--plan', action='store_true', help='print what would run, and stop')
    a = ap.parse_args(argv)
    from exporters.small_step_pin import EXE
    if not os.environ.get('SMALL_STEP_BIN'):
        os.environ['SMALL_STEP_BIN'] = EXE               # unset, the STEP tests skip
    os.environ.setdefault('QUEUE_DISABLED', '1')
    base = git('rev-parse', '--verify', a.base + '^{commit}').strip()
    changed = sorted({*git('diff', '--name-only', base).split('\n'),
                      *git('ls-files', '-o', '--exclude-standard').split('\n')} - {''})
    controls = breaks((ROOT / BREAKS_FILE).read_text(encoding='utf-8'))
    named = changed_controls(breaks(git('show', f'{base}:{BREAKS_FILE}')), controls)
    files, before = tests_for(changed), tree_hash()
    print(f'gate: tree {before} against {base[:10]}; {len(changed)} files changed, {len(files)} test files, '
          f'{len(named)} new or changed controls of {len(controls)}; small_step {os.environ["SMALL_STEP_BIN"]}')
    print('changed: ' + ', '.join(changed), 'controls: ' + ', '.join(named), sep='\n', flush=True)
    stop = missing_tools() + [f'control text found {n} times, not once: {c} ({f})' for n, c, f in loose_anchors(controls)]
    if not files:
        stop.append('nothing changed since the base reaches a test')
    if stop:
        print('GATE STOPPED before any test: ' + '; '.join(stop))
        return 2
    if a.plan:
        print('\n'.join(files))
        return 0
    py = sys.executable
    parts = [('1/4 tests', [py, 'tests/suite.py', '-rfEs', *files], test_faults),
             ('2/4 named controls', [py, BREAKS_FILE, *named], lambda t: control_faults(t, named)),
             ('3/4 controls unfiltered', [py, BREAKS_FILE], control_faults),
             ('4/4 harnesses', [py, 'tools/harnesses.py'], lambda t: [])]
    if not named:
        parts.pop(1)                                     # with no name the runner takes the unfiltered set
    for label, cmd, faults in parts:
        if run(label, cmd, faults):
            print(f'GATE FAILED at {label}')
            return 1
    if tree_hash() != before:
        print('GATE FAILED: the tree changed while it ran')
        return 1
    print(f'GATE PASSED: tree {before} against {base[:10]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Every harness's Chrome starts without component updates (the owner's "msi a", 2026-12-02).

A fresh profile's Chrome fetched its components through Windows' BITS service every few
seconds; on the msi laptop roundtrip_ui froze for about 70 s at 23:15 on 2026-11-27 and
2026-12-01 while BITS stopped and restarted, and the page never settled. The flags every
harness shares live in tests/browser/lib/chrome_flags.js, and every harness takes them there.

The freeze came back on 2026-12-02 and 2026-12-07 with component updates off, each time with a
refused ImmersiveShellBroker activation in msi's log as Chrome woke. So the shared list also
stops Chrome's window-occlusion check, which goes through the Windows shell, and its slowing of
renderers it takes for hidden (the owner's "chrome flags a", 2026-12-08)."""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BROWSER = ROOT / 'tests' / 'browser'
LIB = BROWSER / 'lib' / 'chrome_flags.js'
HARNESSES = sorted(BROWSER.glob('*.js'))
NO_SHELL_WAIT = ('--disable-features=CalculateNativeWinOcclusion', '--disable-backgrounding-occluded-windows',
                 '--disable-renderer-backgrounding')
SHARED = ('--headless=new', '--remote-debugging-port=0', '--no-first-run', '--disable-component-update',
          *NO_SHELL_WAIT)


def test_the_shared_flags_turn_component_updates_off():
    text = LIB.read_text(encoding='utf-8')
    for flag in SHARED:
        assert f"'{flag}'" in text, flag


def test_the_shared_flags_keep_chrome_off_the_shell():
    text = LIB.read_text(encoding='utf-8')
    for flag in NO_SHELL_WAIT:
        assert f"'{flag}'" in text, flag


@pytest.mark.skipif(not shutil.which('node'), reason='node is not on PATH')
def test_the_module_gives_them():
    out = subprocess.run(['node', '-e', "process.stdout.write(JSON.stringify("
                          "require('./tests/browser/lib/chrome_flags').CHROME_FLAGS))"],
                         cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert set(SHARED) <= set(json.loads(out.stdout))


def test_a_change_to_the_flags_reaches_every_harness():
    sys.path.insert(0, str(ROOT / 'tools'))
    import affected
    assert set(affected.harnesses_for(['tests/browser/lib/chrome_flags.js'])) >= {p.stem for p in HARNESSES}


def test_there_are_harnesses():
    assert len(HARNESSES) >= 15


@pytest.mark.parametrize('harness', HARNESSES, ids=[p.stem for p in HARNESSES])
def test_every_harness_starts_chrome_with_the_shared_flags(harness):
    text = harness.read_text(encoding='utf-8')
    assert "require('./lib/chrome_flags')" in text
    spawns = re.findall(r"spawn\(CHROME,\s*\[([^\]]*)\]", text)
    assert len(spawns) == 1, spawns
    args = spawns[0].strip()
    assert args.startswith('...CHROME_FLAGS'), args[:80]
    for flag in SHARED:                              # from the shared list only, never its own copy
        assert flag not in args, flag
    assert '--disable-features' not in args          # Chrome keeps only the last: it would undo the shared one

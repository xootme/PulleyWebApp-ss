"""The Windows small_step the tests, fuzzers, night run and dev server use is the pinned one
(exporters/small_step_pin.py; campaign 2026-11-17-small-step-windows-pin): SmallStep's versioned
exe, by path and sha256, as production's bin/small_step_linux is pinned by its commit. Before it
they ran the shared exe SmallStep replaces at each build. A bump is the one PIN line."""
import hashlib
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))

from exporters import small_step_pin as pin  # noqa: E402


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def test_the_pin_is_a_version_and_a_sha256_in_its_folder():
    assert re.fullmatch(r'\d+\.\d+\.\d+', pin.VERSION) and re.fullmatch(r'[0-9a-f]{64}', pin.SHA256)
    assert Path(pin.EXE) == pin.WINDOWS_DIR / pin.VERSION / 'small_step.exe'


def _run_exe():
    """The Windows exe this run names in SMALL_STEP_BIN, if it is one that exists here."""
    p = os.environ.get('SMALL_STEP_BIN', '')
    return Path(p) if p.lower().endswith('.exe') and Path(p).is_file() else None


def test_the_pinned_exe_is_the_pinned_bytes():
    """Where SmallStep's versioned folder is here (this PC), the pinned exe, its sha256 file and
    version.txt. A test host without it (msi: remote.json copies only the pinned exe, to
    C:\\cct-tests\\bin) checks the bytes of the exe its run names instead, the one the night runs
    (the 11-18 night). With neither, it skips for a reason NIGHT_SKIPS doesn't list: the night fails."""
    if Path(pin.EXE).is_file():
        folder = Path(pin.EXE).parent
        assert _sha(pin.EXE) == pin.SHA256
        assert (folder / 'small_step.exe.sha256').read_text(encoding='utf-8').split()[0].lower() == pin.SHA256
        assert pin.VERSION in (folder / 'version.txt').read_text(encoding='utf-8')
        return
    exe = _run_exe()
    if exe is None:
        pytest.skip('neither SmallStep\'s target/windows nor a SMALL_STEP_BIN exe is on this host')
    assert _sha(exe) == pin.SHA256, f'{exe} is not small_step {pin.VERSION} ({pin.SHA256[:12]}...)'


def test_the_night_the_harnesses_and_the_fuzzer_default_to_the_pin():
    import nightly_test
    assert nightly_test.SMALL_STEP == pin.EXE
    src = (ROOT / 'fuzz_pulley.py').read_text(encoding='utf-8')
    assert 'from exporters.small_step_pin import EXE as _SS_PINNED' in src
    assert '_SS_BIN_DEFAULT = Path(_SS_PINNED)' in src
    assert 'x86_64-pc-windows-gnu' not in (ROOT / 'tools' / 'nightly_test.py').read_text(encoding='utf-8')


def test_the_dev_server_defaults_to_the_pin():
    src = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert "_SS_BIN = os.environ.get('SMALL_STEP_BIN', _SS_PINNED)" in src


def test_production_ships_the_pinned_linux_build():
    """bin/small_step_linux, what the Dockerfile ships to Cloud Run, is SmallStep's static build of
    the LINUX pin's version, byte for byte; SMALL_STEP_MIN_VERSION (the app's run-time check and
    the release's smoke test, tools/release.small_step_min) is that version, so the minimum is never
    raised past the binary that ships (prod ran 0.13.4 under a 0.18 minimum's tests, 2026-11-02);
    and the Windows pin the tests run is no older than what ships. Where SmallStep's
    target/linux-static/<version>/ is here (this PC), its sha256 file names the same bytes."""
    from exporters.step_worker_ss import SMALL_STEP_MIN_VERSION
    version, sha = pin.LINUX
    data = (ROOT / 'bin' / 'small_step_linux').read_bytes()
    assert data[:4] == b'\x7fELF'
    assert hashlib.sha256(data).hexdigest() == sha, f'bin/small_step_linux is not small_step {version} ({sha[:12]}...)'
    assert f'small_step {version}'.encode() in data or version.encode() in data
    as_tuple = lambda v: tuple(int(x) for x in v.split('.'))
    assert SMALL_STEP_MIN_VERSION == as_tuple(version)
    assert as_tuple(pin.VERSION) >= as_tuple(version)
    published = pin.WINDOWS_DIR.parent / 'linux-static' / version / 'small_step_linux.sha256'
    if published.is_file():
        assert published.read_text(encoding='utf-8').split()[0].lower() == sha


@pytest.mark.skipif(not os.environ.get('SMALL_STEP_BIN'), reason='no SMALL_STEP_BIN for this run')
def test_this_run_tests_the_pinned_bytes():
    """Where a run names its own copy (a test host's, from remote.json), it holds the pinned bytes."""
    p = os.environ['SMALL_STEP_BIN']
    if not p.lower().endswith('.exe') or not Path(p).is_file():
        pytest.skip(f'not a Windows exe here: {p}')
    assert _sha(p) == pin.SHA256, f'{p} is not small_step {pin.VERSION} ({pin.SHA256[:12]}...)'

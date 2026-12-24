"""The small_step Windows build this repo's tests, fuzzers, night run and dev server use: SmallStep's
versioned exe (target/windows/<version>/, one folder per version, never rebuilt over), pinned by
path and sha256 (campaign 2026-11-17-small-step-windows-pin; tests/test_small_step_windows_pin.py).
Before it, they ran the one shared exe SmallStep replaces at each build, and a rebuild changed
another app's results mid-gate (2026-11-17). Production runs bin/small_step_linux (Dockerfile),
pinned by LINUX: its version (exporters/step_worker_ss.SMALL_STEP_MIN_VERSION, which the release's
smoke test holds the live service to) and the sha256 of SmallStep's static build of it.

To bump: put the new version and the sha256 from its folder's small_step.exe.sha256 in PIN. To ship
a new Linux build: copy SmallStep's target/linux-static/<version>/small_step_linux to bin/, and put
the version and its small_step_linux.sha256 in LINUX and the version in SMALL_STEP_MIN_VERSION."""
from pathlib import Path

PIN = ('0.43.1', 'e29f9609954aead913a121f821b3a2a1fa302e16fb5cae5c562fabb7b5bd23fa')   # (version, sha256)
VERSION, SHA256 = PIN
WINDOWS_DIR = Path(r'C:\Users\cmyer\Documents\small_step\target\windows')
EXE = str(WINDOWS_DIR / VERSION / 'small_step.exe')

# what production runs: SmallStep's 0.43.1 static Linux build (3a4163c)
LINUX = ('0.43.1', 'ed93ea456544d56cbf41782db9baf53701a0e3d7dd4ab86b97643891b24d11b9')   # (version, sha256)

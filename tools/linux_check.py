"""linux_check.py: this tree's STEP files against an older commit's on Linux, as production makes them: gunicorn,
4 workers on 2 CPUs, bin/small_step_linux. It needs WSL, so it runs on this PC only (CCT_TEST_WHERE=here):

    <python> tools/linux_check.py --base <commit> [--distro ubuntu] [--venv '~/venvs/pulleywebapp-ss'] [--parts bytes errors memory]

bytes: one of each kind of download, byte for byte. errors: what the user is sent when small_step refuses,
crashes, ends silently or hangs (nearly two minutes: the hang waits for the time limit). memory: whether it
grows (tools/linux/serve_check.py). Both copies come through git, so what is tested is what git would ship.
Exit 0 only when serve_check says "differences: 0"."""
import argparse
import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIDE = 'tools/linux/serve_check.py'
RUN = '''set -e
D=$(mktemp -d /tmp/pulley-linux-XXXXXX); trap 'rm -rf "$D"' EXIT
tar -x -C "$D"
chmod +x "$D"/*/bin/small_step_linux
P=$(eval echo %s)/bin/python
"$P" -m compileall -q "$D/old" "$D/new" >/dev/null || true
"$P" -u "$D/serve_check.py" "$D" %s
'''


def in_wsl(distro, script: str, data: bytes = b''):
    """Runs the script as a file of WSL's own: on wsl.exe's command line $VAR is expanded before bash reads it."""
    head = script.encode()
    return subprocess.Popen(['wsl.exe', '-d', distro, '--exec', 'bash', '-c',
                             'f=$(mktemp); head -c %d > "$f"; bash "$f"; c=$?; rm -f "$f"; exit $c' % len(head)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT), head + data


def lf(data: bytes) -> bytes:
    return data if b'\0' in data else data.replace(b'\r\n', b'\n')


def pack(base: str) -> bytes:
    """old/ (the commit's files) and new/ (this tree's, as git sees them), with Linux line ends."""
    out = io.BytesIO()
    archive = subprocess.run(['git', 'archive', base], cwd=ROOT, capture_output=True, check=True).stdout
    names = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=ROOT, capture_output=True,
                           check=True).stdout.decode('utf-8').split('\0')
    skip = ('tests/', 'docs/', 'Pdf/', 'releases/', 'tools/')
    with tarfile.open(fileobj=out, mode='w') as tar, tarfile.open(fileobj=io.BytesIO(archive)) as old:
        def put(name, data):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
        for m in old:
            if m.isfile() and not m.name.startswith(skip):
                put('old/' + m.name, lf(old.extractfile(m).read()))
        for n in sorted(set(names) - {''}):
            if not n.startswith(skip) and (ROOT / n).is_file():
                put('new/' + n, lf((ROOT / n).read_bytes()))
        put('serve_check.py', lf((ROOT / SIDE).read_bytes()))
    return out.getvalue()


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--base', required=True)
    ap.add_argument('--distro', default='ubuntu')
    ap.add_argument('--venv', default='~/venvs/pulleywebapp-ss', help="a Linux venv with the app's requirements")
    ap.add_argument('--parts', nargs='+', choices=('bytes', 'errors', 'memory'), default=['bytes', 'errors'])
    a = ap.parse_args(argv)
    if not re.fullmatch(r'[\w./~-]+', a.venv):
        ap.error('--venv: a plain path')
    data = pack(a.base)
    p, sent = in_wsl(a.distro, RUN % (a.venv, ' '.join(a.parts)), data)
    import threading

    def feed():
        try:
            p.stdin.write(sent)
            p.stdin.close()
        except OSError:
            pass                                         # the other side ended: its words say why
    threading.Thread(target=feed, daemon=True).start()
    text = ''
    for line in p.stdout:
        line = line.replace(b'\0', b'').decode('utf-8', 'replace').rstrip()
        text += line + '\n'
        print(line, flush=True)
    ok = p.wait() == 0 and text.rstrip().endswith('differences: 0')
    print('LINUX CHECK PASSED' if ok else 'LINUX CHECK FAILED')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())

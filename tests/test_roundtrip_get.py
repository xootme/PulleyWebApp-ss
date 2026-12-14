"""tests/browser/roundtrip_ui.js fetches the app's files through curl.exe, never through node itself
(the owner's "pulley roundtrip a", 2026-12-13). Node 24 died mid-download, with exit 0xC0000409 and
no message, with its own http (2 of 3 lanes on 2026-12-13, each the second its server logged a
/download/ request; also 11-02 and 11-15), and before that with its fetch (undici, 10-26 and 10-28).

- no socket of node's own: the harness loads no http, https, net or undici, and its only fetch is
  Chrome's DevTools list;
- its own get (between "// begin get" and "// end get"), run in Node against a local server: the
  status and the exact bytes of a binary file, a 404's body, an empty answer, a query with [ ],
  and no temp file left behind.
"""
import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARNESS = ROOT / 'tests' / 'browser' / 'roundtrip_ui.js'
NODE = shutil.which('node')
CURL = Path(r'C:\Windows\System32\curl.exe')
BLOB = bytes(range(256)) * 800            # 200 KB with every byte value, zeros included


def test_node_opens_no_socket_of_its_own():
    src = HARNESS.read_text(encoding='utf-8')
    assert not re.search(r"""require\(\s*['"](node:)?(http|https|net|undici)['"]\s*\)""", src)
    fetches = [line for line in src.splitlines() if re.search(r'\bfetch\(', line)]
    assert fetches and all('devPort()' in line for line in fetches), fetches     # Chrome's DevTools list only
    assert "execFile(CURL," in src


class _App(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/file'):
            code, body = 200, BLOB
        elif self.path.startswith('/empty'):
            code, body = 200, b''
        else:
            code, body = 404, b'{"error":"nope"}'
        self.send_response(code)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Query', self.path.partition('?')[2])
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.mark.skipif(not NODE or not CURL.exists(), reason="needs Node and Windows' curl.exe")
def test_its_get_brings_back_status_and_bytes_through_curl(tmp_path):
    src = HARNESS.read_text(encoding='utf-8')
    m = re.search(r'// begin get\r?\n(.*?)// end get', src, re.S)
    assert m, 'the get block'
    server = ThreadingHTTPServer(('127.0.0.1', 0), _App)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_address[1]}'
    temp = tmp_path / 'tmp'
    temp.mkdir()
    script = tmp_path / 'run.js'
    script.write_text("""const { execFile } = require('child_process');
const os = require('os'), path = require('path'), fs = require('fs');
""" + m.group(1) + """
(async () => {
  const out = {};
  for (const [k, u] of Object.entries(JSON.parse(process.argv[2]))) {
    const r = await get(u);
    out[k] = { status: r.status, len: r.buf.length, hex: require('crypto').createHash('sha256').update(r.buf).digest('hex'),
               text: r.buf.length < 100 ? r.buf.toString() : null };
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
""", encoding='utf-8')
    urls = {'file': f'{base}/file?a=[1]&b=2', 'missing': f'{base}/missing', 'empty': f'{base}/empty'}
    try:
        run = subprocess.run([NODE, str(script), json.dumps(urls)], capture_output=True, text=True,
                             encoding='utf-8', timeout=60, env={**__import__('os').environ, 'TMP': str(temp),
                                                                 'TEMP': str(temp)})
    finally:
        server.shutdown()
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    import hashlib
    assert got['file'] == {'status': 200, 'len': len(BLOB), 'hex': hashlib.sha256(BLOB).hexdigest(), 'text': None}
    assert got['missing']['status'] == 404 and got['missing']['text'] == '{"error":"nope"}'
    assert got['empty']['status'] == 200 and got['empty']['len'] == 0
    assert list(temp.iterdir()) == []                         # each answer's file is removed

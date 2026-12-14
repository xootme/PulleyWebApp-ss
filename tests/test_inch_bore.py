"""An inch bore under 1 in can be typed (the owner's "pulley inch bore b", 2026-12-13; found by the
B1 check of UXReview's 2026-12-12 review). clampBore ran on every Bore keystroke, and in inch the
field reads mm, so a first "0" read as 0 mm and was set to 1 mm (0.0394 in) at once: 0.25 in could
never be typed, with a comma or a point. Now it leaves the field the person is typing in alone, as
the hub fields do; leaving it (change) clamps at once. tests/browser/dims_ui.js types it for real."""
import json
import re
import shutil
import subprocess

import pytest

NODE = shutil.which("node")


def _function(page, name):
    m = re.search(r"\nfunction " + re.escape(name) + r"\(.*?\r?\n}\r?\n", page, re.S)
    assert m, name
    return m.group(0)


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_bore_being_typed_is_not_clamped(client, tmp_path):
    page = client.get('/').get_data(as_text=True)
    assert 'id="bore" min="1"' in page and 'onchange="clampBore(this, true)"' in page
    assert page.count('onchange="clampBore(this, true)"') == 2           # Bore and Pulley 2 Bore
    src = r"""
class Event { constructor(type) { this.type = type; } }
const document = { activeElement: null };
function _validateBore() {}
const fired = [];
const field = v => ({ id: 'bore', value: String(v), dispatchEvent(e) { fired.push(e.type); } });
""" + _function(page, 'clampBore') + r"""
const seen = {};
const typing = field(0); document.activeElement = typing; clampBore(typing); seen.typing = String(typing.value);
const other = field(0); clampBore(other); seen.notFocused = String(other.value);            // set by the page
const left = field(0.5); document.activeElement = left; clampBore(left, true); seen.left = String(left.value);
seen.fired = fired;
const fine = field(6.35); document.activeElement = null; clampBore(fine); seen.fine = fine.value;
console.log(JSON.stringify(seen));
"""
    path = tmp_path / "run.js"
    path.write_text(src, encoding="utf-8")
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"typing": "0", "notFocused": "1", "left": "1", "fired": ["input"],
                                      "fine": "6.35"}

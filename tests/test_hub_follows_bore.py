"""The page's own functions, run in Node (as test_page_idle.py does), for two of UXReview's
2026-12-12 findings, the owner's "ux pulley rec":
- B2 (a): a Hub OD or Height nobody typed follows the bore and the set screw both ways, by the
  page's own rule (_initHubDefaults: OD 2 × bore, height 10 mm or the screw's least): a 55 mm
  bore put right to 5.5 left the hub at 56 mm. One typed, set by an Auto-fix or loaded with a
  design (_userSet) stays the user's, only clamped.
- B3: the Bore field's limit line measures from the root the check reports, less 1.5 mm of wall
  each side, the owner's "pulley wall b" (_validateBore); it measured from the OD and called it the groove diameter.
tests/browser/bore_ui.js drives the same in Chrome."""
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


@pytest.fixture
def page(client, monkeypatch):
    monkeypatch.setenv('QUEUE_DISABLED', '1')
    return client.get('/').get_data(as_text=True)


def _run(tmp_path, src):
    path = tmp_path / "run.js"
    path.write_text(src, encoding="utf-8")
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# a field as the page's: value, min/max as strings; any other element a do-nothing stand-in
FIELD = r"""
function field(value, min = '') { return { value: String(value), min: String(min), max: '', dataset: {} }; }
const stub = () => ({ value: '', checked: false, disabled: false, textContent: '',
                      classList: { toggle() {}, contains: () => false } });
const els = {};
const document = { getElementById: id => els[id] || (els[id] = stub()), activeElement: null };
"""


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_bore_change_moves_the_hub_nobody_typed(page, tmp_path):
    """The page's own bore handler (_updateHubMaxValues, on every Bore keystroke) does it."""
    src = (FIELD + _function(page, '_hubFollows') + _function(page, '_clampHubInput')
           + _function(page, '_updateHubMaxValues') + r"""
function _syncSpokeHubLock() {}
els.bore = field(55); els.hub1_od = field(16);
const seen = {};
_updateHubMaxValues(1); seen.bore55 = els.hub1_od.value;
els.bore.value = '5.5'; _updateHubMaxValues(1); seen.bore5_5 = els.hub1_od.value;
els.hub1_od.value = '30'; els.hub1_od._userSet = true;       // typed
els.bore.value = '55'; _updateHubMaxValues(1); seen.typedClamped = String(els.hub1_od.value);
els.bore.value = '5.5'; _updateHubMaxValues(1); seen.typedKept = String(els.hub1_od.value);
console.log(JSON.stringify(seen));
""")
    assert _run(tmp_path, src) == {"bore55": "110.0", "bore5_5": "11.0", "typedClamped": "56",
                                   "typedKept": "56"}


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_a_height_nobody_typed_follows_the_set_screw(page, tmp_path):
    """onHubChange: the screw's least height raises an untyped Hub Height, and lets it back to 10."""
    src = (FIELD + _function(page, '_hubFollows') + _function(page, '_clampHubInput')
           + _function(page, 'onHubChange') + r"""
let least = 14;
const minHubHeight = () => least, isSetScrewValue = () => true, boreShape = () => 'round', isHexBore = () => false;
function _lockRetentionForSpline() {} function _updateHubMaxValues() {} function _syncScrewHole() {}
function _validateHub() {} function saveSettings() {} function schedulePreview() {}
els.hub1_height = field(10, 1); els.hub1_od = field(20, 6); els.hub1_retention = field('set_screw_std');
const seen = {};
onHubChange(1); seen.bigScrew = els.hub1_height.value;
least = 6; onHubChange(1); seen.smallScrew = els.hub1_height.value;
els.hub1_height.value = '12'; els.hub1_height._userSet = true; least = 14;
onHubChange(1); seen.typedClamped = String(els.hub1_height.value);
least = 6; onHubChange(1); seen.typedKept = String(els.hub1_height.value);
console.log(JSON.stringify(seen));
""")
    assert _run(tmp_path, src) == {"bigScrew": "14.0", "smallScrew": "10.0", "typedClamped": "14",
                                   "typedKept": "14"}


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_the_bore_limit_line_measures_from_the_root(page, tmp_path):
    m = re.search(r"\nlet _dimsRoot = \[\];", page)
    assert m, "the page keeps the check's root diameters"
    src = FIELD + "let _dimsRoot = [];\n" + _function(page, '_validateBore') + r"""
const CCTUnits = { fmt: (v, d) => `${Number(v).toFixed(d)} mm` };      // cct_units.js's, in mm
const currentSpec = { tooth_ht: 0 }, currentSpec2 = null;
const boreReach = n => parseFloat(els[n === 1 ? 'bore' : 'p2_bore'].value);
els.bore = field(55); els.od = field(12.22);
els['bore-warn-1'] = { textContent: '', style: { display: 'none' } };
els.spokes1_enabled = { checked: false };
const seen = {};
_validateBore(1); seen.noRootYet = els['bore-warn-1'].style.display;
_dimsRoot = [10.70];
_validateBore(1); seen.text = els['bore-warn-1'].textContent;
els.bore.value = '7.7'; _validateBore(1); seen.atLimit = els['bore-warn-1'].style.display;
console.log(JSON.stringify(seen));
"""
    assert _run(tmp_path, src) == {
        "noRootYet": "none",
        "text": "⚠ Bore 55.00 mm exceeds limit of 7.70 mm (root diameter 10.70 mm, less 1.5 mm of wall each side)",
        "atLimit": "none"}

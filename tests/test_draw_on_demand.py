"""The page's 3D view draws on demand (cct_common 0.98.0's onDemand), the cure for design 1007's
stall: drawing every frame on software WebGL queued frames that held the next page 28-100 s
(the 2026-12-14 profile, 6 of 6 runs; 1.9 s with the context released before leaving).

With onDemand the viewer draws by itself for the controls, a resize, frame/snap and models added
or removed. What the page changes in place must ask (requestRender): the Turn's angle (each tick
and at rest) and the Drive / Pulley 1 / Pulley 2 picker. Missing one leaves the view stale, which
the harnesses can't see (they read the meshes, not the pixels), so this runs the page's own
functions in Node and counts the asks. roundtrip_ui's design 1007 meets the whole of it."""
import json
import re
import shutil
import subprocess

import pytest

NODE = shutil.which('node')


def _page(client):
    return client.get('/').get_data(as_text=True)


def _fn(page, name):
    m = re.search(rf"\nfunction {name}\(.*?\r?\n}}\r?\n", page, re.S)
    assert m, name
    return m.group(0)


def test_the_view_is_made_on_demand(client):
    page = _page(client)
    m = re.search(r"threeViewer = createViewer\(.*?\n  \}\);", page, re.S)
    assert m, 'createViewer'
    assert re.search(r"\n\s*onDemand: true,", m.group(0))


@pytest.mark.skipif(not NODE, reason="needs Node (the browser harnesses' runtime)")
def test_what_the_page_moves_in_place_asks_for_a_frame(client, tmp_path):
    page = _page(client)
    tick = re.search(r"\n    onTick: dt => \{.*?\n    \},\n", page.replace('\r\n', '\n'), re.S)
    assert tick, 'onTick'
    js = r"""
let asks = 0;
const threeViewer = { requestRender() { asks++; } };
const els = { view3d_which: { value: 'drive' }, dual_enable: { checked: true } };
const document = { getElementById: id => els[id] };
const meshes = [{ isMesh: true, userData: { part: '1' }, visible: true }, { isMesh: true, userData: { part: '2' }, visible: true }];
const threeScene = { traverse: f => meshes.forEach(f) };
let threeModel = {}, threeModel2 = {}, threeBelt = null, beltBase = null, threeSplineParts = [];
let turnOn = false, turnU = 0, shown = true;
let turnMotion = { origins: [[0, 0], [50, 0]], rates: [1, 0.5], belt: { r_eff: 10 } };
const _turnAbout = () => {}, _beltPlace = () => {}, syncSpinButton = () => {}, _fitCameraToScene = () => {};
const _turnShown = () => shown, _turnRate = () => 1;
""" + _fn(page, 'setTurnAngle') + _fn(page, 'applyView3dWhich') + r"""
const viewer = {""" + tick.group(0) + r"""};
const seen = {};
asks = 0; setTurnAngle(0.5); seen.turned = asks;                           // the angle set: draw
asks = 0; applyView3dWhich(false); seen.picker = asks;                     // shown/hidden: draw
seen.idleTick = viewer.onTick(0.016);                                       // Turn off: no frame
turnOn = true; asks = 0; seen.turningTick = viewer.onTick(0.016); seen.tickAsks = asks;
shown = false; seen.hiddenTick = viewer.onTick(0.016);                      // not on the Drive view
console.log(JSON.stringify(seen));
"""
    path = tmp_path / 'run.js'
    path.write_text(js, encoding='utf-8')
    out = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding='utf-8', timeout=60)
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout)
    assert seen['turned'] >= 1, 'a Turn step asks for its frame'
    assert seen['picker'] >= 1, 'the picker asks for a frame'
    assert seen['idleTick'] is False and seen['hiddenTick'] is False, 'no frame while nothing turns'
    assert seen['turningTick'] is True, "the Turn's tick draws its frame"

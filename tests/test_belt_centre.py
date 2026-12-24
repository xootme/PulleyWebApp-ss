"""A drive's belt is centred on the pulleys' width in its STEP files, as the 3D view shows it (the owner's
"belt centre yes", 2026-12-24): a 10 mm belt on 16 mm pulleys runs from 3 to 13 mm, not 0 to 10."""
import os

import pytest

import app as A
from exporters import assembly

DRIVE = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'bore': '8', 'belt_height': '10', 'dual': 'true',
         'p2_teeth': '40', 'p2_bore': '8', 'center_distance': '150', 'clearance_height': '6'}
FLANGED = {**DRIVE, 'flange_enabled': '1', 'flange_3dprint': '1', 'p2_flange_enabled': '1', 'p2_flange_3dprint': '1'}
needs_ss = pytest.mark.skipif(not os.path.isfile(A._SS_BIN), reason='no small_step')


@pytest.fixture
def client():
    A.app.config['TESTING'] = True
    with A.app.test_client() as c:
        yield c


def _heights(data, tmp_path):
    """[(length along x, bottom, top)] of each solid, longest first: the belt spans both pulleys."""
    pytest.importorskip('OCP')
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    f = tmp_path / 'drive.step'
    f.write_bytes(data)
    r = STEPControl_Reader()
    assert r.ReadFile(str(f)) == 1
    r.TransferRoots()
    out, ex = [], TopExp_Explorer(r.OneShape(), TopAbs_SOLID)
    while ex.More():
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(ex.Current(), box, False, False)
        x0, _, z0, x1, _, z1 = box.Get()
        out.append((x1 - x0, z0, z1))
        ex.Next()
    return sorted(out, reverse=True)


@needs_ss
@pytest.mark.parametrize('path', ['/download/assembly-step', '/download/all-step'])
@pytest.mark.parametrize('clearance,low', [('6', 3.0), ('0', 0.0), ('', 0.0)], ids=['wider', 'same width', 'blank'])
def test_the_belt_is_centred_in_the_file(client, tmp_path, path, clearance, low):
    r = client.get(path, query_string={**DRIVE, 'clearance_height': clearance})
    assert r.status_code == 200, r.data[:300]
    belt, *pulleys = _heights(r.data, tmp_path)
    assert belt[0] > 150 and belt[1:] == pytest.approx((low, low + 10), abs=1e-5)
    assert len(pulleys) == 2
    for p in pulleys:
        assert p[1:] == pytest.approx((0, 10 + 2 * low), abs=1e-5)


@needs_ss
def test_the_background_all_parts_file_is_the_same(client, monkeypatch, tmp_path):
    """The page's all-parts job sends the worker the same belt as the link."""
    monkeypatch.setenv('PULLEY_TESTING', '1')
    sent = []
    monkeypatch.setattr(A, '_run_ss_worker', lambda kw, **k: sent.append(kw['belt_kw']) or b'ISO-10303-21;')
    client.get('/download/all-step', query_string=DRIVE)
    client.post('/api/download/all-step-async', json=DRIVE)
    assert len(sent) == 2 and sent[0] == sent[1] and sent[0]['z_mm'] == 3.0


@needs_ss
def test_a_belt_by_itself_is_not_moved(client, tmp_path):
    r = client.get('/download/belt-step', query_string=DRIVE)
    [belt] = _heights(r.data, tmp_path)
    assert belt[1:] == pytest.approx((0, 10), abs=1e-5)


@pytest.mark.parametrize('q', [DRIVE, {**DRIVE, 'clearance_height': '0.5'}, FLANGED], ids=['wider', 'half', 'flanged'])
def test_the_step_and_the_3d_view_agree(client, monkeypatch, q):
    """The 3D view's own belt height, taken from what it draws."""
    places, real = [], A.generate_drive_stl_preview
    monkeypatch.setattr(A, 'generate_drive_stl_preview', lambda *a, **k: places.append(k['place']) or real(*a, **k))
    assert client.get('/api/preview-stl', query_string={**q, 'part': 'belt-motion'}).status_code == 200
    [belt] = [p for p in assembly.manifest(q)['parts'] if p.get('make') == {'kind': 'belt'}]
    assert belt['placement']['origin'] == [0.0, 0.0, places[0]['belt_z']]
    assert places[0]['belt_h'] == float(q['belt_height'])

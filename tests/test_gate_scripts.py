"""The gate and comparison scripts (tools/gate.py, compare_stl.py, compare_step.py, linux_check.py) say no
when they should: a script that passes on nothing, or on a fault, is worse than none (2026-12-24)."""
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import compare_step  # noqa: E402
import compare_stl  # noqa: E402
import gate  # noqa: E402
import linux_check  # noqa: E402


# -- gate.py -------------------------------------------------------------------
# A control's own break takes its text out, so in a control's run this check would catch every control
# (Dowel Frame's find, 2026-12-24). cct_common's runner leaves such tests out only when their file
# imports neg_controls; this one reads the file through gate.
@pytest.mark.skipif(bool(os.environ.get('CCT_NEG_CONTROL')), reason="a control's own break takes its text out")
def test_every_controls_text_is_in_its_file_once():
    controls = gate.breaks((ROOT / gate.BREAKS_FILE).read_text(encoding='utf-8'))
    assert len(controls) > 250
    assert gate.loose_anchors(controls) == []


def test_in_a_controls_run_that_check_stands_aside():
    r = subprocess.run([sys.executable, '-m', 'pytest', '-v', '-p', 'no:cacheprovider', '-W', 'ignore',
                        'tests/test_gate_scripts.py::test_every_controls_text_is_in_its_file_once'],
                       cwd=ROOT, env={**os.environ, 'CCT_NEG_CONTROL': 'any'}, capture_output=True,
                       text=True, encoding='utf-8', errors='replace', timeout=120)
    assert '1 skipped' in r.stdout and 'failed' not in r.stdout, r.stdout[-2000:]


def test_outside_one_a_missing_text_fails_it(monkeypatch):
    controls = {f'c{i}': ('tools/gate.py', 'BREAKS_FILE = ', '') for i in range(300)}
    monkeypatch.setattr(gate, 'breaks', lambda text: controls)
    test_every_controls_text_is_in_its_file_once()
    controls['gone'] = ('tools/gate.py', 'no such ' + 'text', '')
    with pytest.raises(AssertionError):
        test_every_controls_text_is_in_its_file_once()


def test_a_text_that_is_gone_or_there_twice_is_named(tmp_path):
    (tmp_path / 'a.py').write_bytes(b'x = 1\r\ny = 2\r\nz = 3\nz = 3\n')
    controls = {'fine': ('a.py', 'x = 1\ny = 2\n', ''), 'gone': ('a.py', 'w = 0', ''), 'twice': ('a.py', 'z = 3', ''),
                'no file': ('b.py', 'x', '')}
    assert gate.loose_anchors(controls, tmp_path) == [(0, 'gone', 'a.py'), (2, 'twice', 'a.py'), (0, 'no file', 'b.py')]


def test_new_and_changed_controls_are_named():
    old = {'same': ('a', 'b', 'c'), 'moved': ('a', 'b', 'c'), 'dropped': ('a', 'b', 'c')}
    assert gate.changed_controls(old, {'same': ('a', 'b', 'c'), 'moved': ('a', 'B', 'c'), 'new': ('d', 'e', 'f')}) == ['moved', 'new']


def test_the_tests_a_change_reaches():
    assert gate.tests_for(['requirements.txt']) == gate.affected.all_tests()
    of_app = gate.tests_for(['app.py'])
    assert 'tests/test_step_in_process.py' in of_app and 'tests/test_belt_centre.py' in of_app
    assert gate.tests_for(['tests/test_labels.py']) == ['tests/test_labels.py']
    assert gate.tests_for(['DECISIONS.md']) == []


@pytest.mark.parametrize('text, bad', [
    ('2893 passed, 53 skipped in 200 s', 0),
    ('no tests ran in 0.1 s', 1),
    ('0 passed', 1),
    ('SKIPPED [3] tests/test_a.py:9: no small_step\n40 passed', 1),
    ('SKIPPED [3] tests/test_a.py:9: Nightly random tests\n40 passed', 0)])
def test_a_test_run_must_have_run(text, bad):
    assert len(gate.test_faults(text)) == bad


def test_a_control_run_must_have_caught_each_named_one():
    text = 'caught  belt: centred  (3 tests, 9 s)\nmissed: none\n'
    assert gate.control_faults(text, ['belt: centred']) == []
    assert gate.control_faults(text, ['belt: centred', 'spokes: thin']) == ['not run: spokes: thin']
    assert gate.control_faults('MISSED  belt: centred  (3 tests)\nmissed: belt: centred\n') == ['not "missed: none"']
    assert gate.control_faults('') == ['not "missed: none"']


def test_a_part_that_exits_1_fails_whatever_it_prints(capsys):
    assert gate.run('x', [sys.executable, '-c', 'print("9 passed"); raise SystemExit(1)'], gate.test_faults) == ['exit 1']
    assert gate.run('x', [sys.executable, '-c', 'print("9 passed")'], gate.test_faults) == []


# -- compare_stl.py ------------------------------------------------------------
def test_a_shape_too_far_an_open_file_and_a_new_status_are_faults():
    row = dict(name='a', off=0.0001, closed=(False, True))
    assert compare_stl.verdict([row], {'a': (200, 200)}, 0.002) == []
    assert len(compare_stl.verdict([dict(row, off=0.003)], {}, 0.002)) == 1
    assert len(compare_stl.verdict([dict(row, off=float('nan'))], {}, 0.002)) == 1
    assert len(compare_stl.verdict([dict(row, closed=(True, False))], {}, 0.002)) == 1
    assert len(compare_stl.verdict([], {'a': (200, 400)}, 0.002)) == 1


def test_a_cut_leaves_the_hole_out_and_sees_a_moved_wall():
    import trimesh
    tube = lambda r: trimesh.creation.annulus(r_min=r, r_max=10, height=4, sections=64)      # noqa: E731
    a, b = compare_stl.cut(tube(5), 1), compare_stl.cut(tube(5.01), 1)
    assert len(a.interiors) == 1
    assert a.boundary.hausdorff_distance(b.boundary) == pytest.approx(0.01, abs=1e-4)


# -- compare_step.py -----------------------------------------------------------
STEP = """ISO-10303-21;
HEADER;
FILE_NAME('a','2026-12-24T01:02:03',(''),(''),'','','');
ENDSEC;
DATA;
#1=CARTESIAN_POINT('',(0.,0.,1.));
#2=PLANE('',#1);
#3=ADVANCED_FACE('',(#2),.T.);
#4=MANIFOLD_SOLID_BREP('screw #10-24 × 25; mm',#3);
ENDSEC;
END-ISO-10303-21;
"""


def _parse(tmp_path, text):
    (tmp_path / 'a.step').write_bytes(text.encode('utf-8'))
    return compare_step.parse(tmp_path / 'a.step')


def test_other_numbers_are_the_same_file_and_other_shapes_are_not(tmp_path):
    a = _parse(tmp_path, STEP)
    assert a['names'] == {'screw #10-24 × 25; mm': 1} and a['missing'] == []
    moved = STEP.replace('#1=', '#71=').replace("'',#1)", "'',#71)").replace('T01:02:03', 'T04:05:06')
    assert compare_step.differences(a, _parse(tmp_path, moved)) == []
    faults = lambda text: ' '.join(compare_step.differences(a, _parse(tmp_path, text)))       # noqa: E731
    assert 'faces' in faults(STEP.replace('(0.,0.,1.)', '(0.,0.,2.)'))
    assert 'not in it' in faults(STEP.replace("'',#1)", "'',#9)"))


def test_a_garbled_or_changed_name_is_a_fault(tmp_path):
    old, asked = _parse(tmp_path, STEP)['names'], ['screw #10-24 × 25; mm']
    faults = lambda text: compare_step.name_faults(old, _parse(tmp_path, text)['names'], asked)     # noqa: E731
    assert faults(STEP) == []
    assert len(faults(STEP.replace('#10-24', '#71-24'))) == 1
    assert len(faults(STEP.replace('×', 'Ã\x97'))) == 2                        # not there whole, and garbled


def test_opencascades_reading_is_held():
    a = [2, 40, True, 1000.0, 500.0, [0, 0, 0, 1, 1, 1]]
    assert compare_step.occ_faults(a, [2, 40, True, 1000.0 + 1e-9, 500.0, [0, 0, 0, 1, 1, 1]]) == []
    for i, v in ((0, 1), (1, 41), (2, False), (3, 1000.1), (4, 501.0), (5, [0, 0, 0, 1, 1, 1.01])):
        assert len(compare_step.occ_faults(a, [*a[:i], v, *a[i + 1:]])) == 1, i
    assert compare_step.occ_faults(a, ['unread'])


# -- linux_check.py ------------------------------------------------------------
def test_the_linux_copies_have_the_program_and_no_windows_line_ends():
    with tarfile.open(fileobj=io.BytesIO(linux_check.pack('HEAD'))) as tar:
        names = set(tar.getnames())
        for v in ('old', 'new'):
            assert {f'{v}/app.py', f'{v}/gunicorn.conf.py', f'{v}/bin/small_step_linux', f'{v}/templates/index.html'} <= names
            assert b'\r\n' not in tar.extractfile(f'{v}/app.py').read()
            assert tar.extractfile(f'{v}/bin/small_step_linux').read(4) == b'\x7fELF'
        assert 'serve_check.py' in names and not [n for n in names if '/tests/' in n]

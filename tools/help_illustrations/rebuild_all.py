"""Rebuild every help picture that shows the app's own output, after a change of the geometry.

    python tools/help_illustrations/rebuild_all.py [--shots <running app's url>]

Fetches each build_*.py's sources through the app's test client (the URLs in their docstrings), with
--shots also the 3D preview's snapshots (shoot3d.js, one after the other: it uses one Chrome port),
then runs every builder. A builder that fails is named and the exit code is 1."""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

FIT = dict(print_extra='0', clearance_preset='STANDARD', backlash_preset='STANDARD')
FLAT = dict(FIT, family='HTD', pitch='5M', teeth='40', bore='8')
SPOKES = dict(FLAT, spokes_enabled='1', spokes_hub_od='18', spokes_rim_depth='3', spokes_width='5',
              spokes_count='6', spokes_fillet_tip='1.5', spokes_fillet_base='2')
HUB = dict(FIT, family='HTD', pitch='5M', teeth='24', bore='12', belt_height='10', clearance_height='0.5')
FLANGE = dict(HUB, flange_enabled='1', flange_angle='15', flange_rim_radius='3')
NUB = dict(FLANGE, flange_3dprint='1', flange_height='1.5', flange_top_separate='1', flange_nubs_enabled='1',
           flange_nub_count='4', flange_nub_dia='3', flange_nub_height='2', flange_nub_allowance='0.2')


def sources():
    """(file, route, query) of every source that isn't fetched by its own builder."""
    svg, stl = '/download/svg', '/download/stl'
    for d in (5, 8, 12):
        yield f'bore_{d}.svg', svg, dict(FLAT, teeth='20', bore=str(d))
    for t, b in ((0, 0), (3, 0), (0, 3)):
        yield f'fillet_t{t}_b{b}.svg', svg, dict(SPOKES, spokes_fillet_tip=str(t), spokes_fillet_base=str(b))
    for d in (14, 20, 26):
        yield f'hub_{d}.svg', svg, dict(SPOKES, spokes_hub_od=str(d))
    for d in (2, 4, 6):
        yield f'rim_{d}.svg', svg, dict(SPOKES, spokes_rim_depth=str(d))
    for n in (4, 6, 8):
        yield f'spokes_{n}.svg', svg, dict(SPOKES, spokes_count=str(n))
    for w in (3, 5, 8):
        yield f'width_{w}.svg', svg, dict(SPOKES, spokes_width=str(w))
    yield 'layer_spoked.svg', svg, SPOKES
    yield 'layer_rim.svg', '/download/svg-rim', SPOKES
    for line in (HERE / 'drive_params.txt').read_text().splitlines():
        tag, n1, n2, _belt, c = line.split()
        yield f'drive_{tag}.svg', '/download/belt-svg', dict(FLAT, teeth=n1, p2_teeth=n2, p2_bore='8', dual='true',
                                                              center_distance=c, p2_print_extra='0')
    hub = dict(HUB, hub_od='26', hub_height='12')
    yield 'hub/none.stl', stl, hub
    yield 'hub/dshaft.stl', stl, dict(hub, hub_flat_depth='1')
    yield 'hub/keyway.stl', stl, dict(hub, hub_keyway_w='4', hub_keyway_h='2.6')
    for f in ('0.5', '1', '2'):
        yield f'hub/flat_{f}.stl', stl, dict(hub, hub_flat_depth=f)
    for w in ('3', '4', '6'):
        yield f'hub/kw_w_{w}.stl', stl, dict(hub, hub_keyway_w=w, hub_keyway_h='2.6')
    for h in ('1.5', '2.6', '4'):
        yield f'hub/kw_h_{h}.stl', stl, dict(hub, hub_keyway_w='4', hub_keyway_h=h)
    yield 'flange/metal_pulley.stl', stl, dict(FLANGE, flange_3dprint='0', flange_plate_height='1', flange_bend_radius='0')
    yield 'flange/p3d_merged.stl', stl, dict(FLANGE, flange_3dprint='1', flange_height='1.5', flange_top_separate='0')
    yield 'flange/nub_pulley.stl', stl, NUB
    yield 'flange/nub_top.stl', '/download/flange-stl', dict(NUB, flange_which='top')
    yield 'flange/sup_asm.stl', '/download/flange-assembly', dict(
        FLANGE, flange_3dprint='1', flange_height='1.5', flange_top_separate='0', flange_supports_enabled='1',
        flange_support_nozzle_dia='0.4', flange_support_max_spacing='10', flange_support_air_gap='0.2', hub_height='0',
        spokes_width='4', spokes_fillet_tip='1', spokes_fillet_base='1.5', spokes_count='4')
    for h in ('0', '6', '3'):
        yield f'spokes3d/h{h}.stl', stl, dict(SPOKES, belt_height='10', clearance_height='0.5', spokes_height=h)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--shots', metavar='URL')
    a = ap.parse_args()
    import app as A
    A.app.testing = True
    client, failed = A.app.test_client(), []
    for name, route, query in sources():
        r = client.get(route, query_string=query)
        if r.status_code != 200:
            failed.append(f'{name}: {r.status_code} {r.get_data(as_text=True)[:200]}')
            continue
        (HERE / name).write_bytes(r.data)
    if a.shots:
        for steps in sorted(HERE.glob('*/shot_*.json')):
            if subprocess.run(['node', str(HERE / 'shoot3d.js'), a.shots, str(steps.with_suffix('.png')), str(steps)],
                              timeout=180).returncode:
                failed.append(f'{steps.name}: no snapshot')
    for b in sorted(HERE.glob('build_*.py')):
        r = subprocess.run([sys.executable, '-W', 'ignore', str(b)], cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
                           errors='replace', timeout=300)
        if r.returncode:
            failed.append(f'{b.name}: {(r.stderr or r.stdout).strip()[-300:]}')
    print(*(failed or ['every help picture rebuilt']), sep='\n')
    return bool(failed)


if __name__ == '__main__':
    sys.exit(main())

"""compare_step.py: the app's STEP files made by two small_step builds, for a move of the pin.

    <python> tools/compare_step.py --new <small_step.exe> [--old <small_step.exe>]     (old: the pinned one)

The designs: one of each kind of download, and every sample pulley of the site when its file is here
(CCT_SAMPLES_JSON), each as a part, an assembly and its flanges. One assembly's parts are given names
with "#10" and "×" in them (0.43.0 garbled those). A build may name a solid after its part, or
a file's outer product after the file: such new names are listed by kind, not called faults. In each pair:
- every face written out in full, following what it refers to, with the solids, colours, places,
  products and header: two builds may number and share entities differently, never say another shape;
- every name the app gave a part is in the new file whole, no name is garbled, and no line refers to
  an entity that isn't there;
- OpenCASCADE reads both (CCT_OCC_PYTHON, else this interpreter): valid, as many solids and faces,
  volume, area and box alike.
Exit 1 on a difference, 2 when nothing was compared."""
import argparse
import collections
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = os.environ.get('CCT_SAMPLES_JSON', r'C:\Users\cmyer\Documents\CCT_WebSite\site\data\samples.generated.json')
ODD = 'screw #10-24 × 25 mm'                              # as a part's name, with the part's own after it
SAME = 1e-6                                              # relative (volume, area) and mm (box)

ONE = {'family': 'HTD', 'pitch': '5M', 'teeth': '20', 'bore': '8', 'belt_height': '10'}
DRIVE = {**ONE, 'p2_teeth': '40', 'p2_bore': '8', 'center_distance': '150', 'dual': 'true'}
SPOKED = {**ONE, 'teeth': '60', 'spokes_enabled': '1', 'spokes_count': '5', 'spokes_width': '6',
          'spokes_rim_depth': '6', 'spokes_hub_od': '24', 'hub_od': '24', 'hub_height': '8'}
SPLINE = {**ONE, 'teeth': '40', 'bore_shape': 'spline', 'spline_type': 'involute', 'spline_m': '1.5',
          'spline_z': '16', 'spline_pa': '30'}
FLANGED = {**ONE, 'flange_enabled': '1', 'flange_3dprint': '1'}
SCREWED = {**ONE, 'teeth': '24', 'hub_od': '24', 'hub_height': '8', 'hub_screw_size': 'M3', 'hub_screw_count': '2'}
KINDS = [('one', '/download/step', ONE), ('drive', '/download/assembly-step', DRIVE),
         ('all', '/download/all-step', DRIVE), ('belt', '/download/belt-step', DRIVE),
         ('flange', '/download/flange-step', FLANGED), ('spoked', '/download/step', SPOKED),
         ('spline', '/download/step', SPLINE), ('screwed', '/download/step', SCREWED),
         ('wide drive', '/download/assembly-step', {**DRIVE, 'clearance_height': '6'}),
         ('odd names', '/download/assembly-step', {**SPLINE, 'dual': 'true', 'p2_teeth': '40', 'p2_bore': '8',
                                                   'center_distance': '250'})]


def jobs() -> list:
    out, seen = list(KINDS), set()
    if not os.path.isfile(SAMPLES):
        print(f'the site\'s samples are not here ({SAMPLES}): the {len(KINDS)} kinds only', flush=True)
        return out
    for s in json.loads(Path(SAMPLES).read_text(encoding='utf-8')).get('samples', []):
        q = dict(parse_qsl(s.get('link_query', '')))
        key = json.dumps(q, sort_keys=True)
        if s.get('app') != 'pulley' or key in seen:
            continue
        seen.add(key)
        out.append((s['slug'], '/download/step', q))
        if q.get('dual') == 'true':
            out.append((s['slug'] + ' drive', '/download/assembly-step', q))
        if q.get('flange_enabled', '').lower() in ('1', 'true', 'on'):
            out.append((s['slug'] + ' flange', '/download/flange-step', q))
    return out


def make(out: str):
    """In a process of its own, with SMALL_STEP_BIN set: every job's file."""
    os.environ['QUEUE_DISABLED'] = '1'
    sys.path.insert(0, str(ROOT))
    os.chdir(ROOT)
    import app as A
    from exporters import assembly
    client, plain, got, asked = A.app.test_client(), assembly.manifest, {}, []

    def named(*args, **kw):
        m = plain(*args, **kw)
        for p in m['parts'] if odd else ():
            p['name'] = f"{ODD} {p['name']}"
            if 'extrude' in p:
                p['extrude'] = {**p['extrude'], 'name': p['name']}
        asked.extend(p['name'] for p in m['parts'])
        return m
    assembly.manifest = named
    start = time.perf_counter()
    for i, (name, path, q) in enumerate(jobs()):
        odd = name == 'odd names'
        asked.clear()
        r = client.get(path, query_string=q)
        got[name] = [i, r.status_code, '' if r.status_code == 200 else r.get_data(as_text=True)[:200], sorted(set(asked))]
        Path(out, f'{i}.step').write_bytes(r.data)
    Path(out, 'got.json').write_text(json.dumps(dict(got=got, took=time.perf_counter() - start)))


def parse(path) -> dict:
    """What the file says, whatever its entities' numbers and however they are shared."""
    sys.setrecursionlimit(20000)
    text = Path(path).read_bytes().decode('utf-8', errors='replace')
    head, body = text.split('DATA;', 1)
    quoted = r"'(?:[^']|'')*'"
    line = re.compile(rf"#(\d+)\s*=\s*((?:{quoted}|[^';])*);")
    ents = {int(n): re.sub(r'\s*\n\s*', '', b) for n, b in line.findall(body)}
    refs = re.compile(rf'({quoted})|#(\d+)')
    memo, missing = {}, set()

    def full(i):
        if i not in memo:
            s = ents.get(i)
            if s is None:
                missing.add(i)
                return 'missing'
            curve = re.match(rf'\s*TRIMMED_CURVE\s*\({quoted},\s*#(\d+)', s)
            memo[i] = full(int(curve[1])) if curve else hashlib.md5(
                refs.sub(lambda m: m[1] or full(int(m[2])), s).encode()).hexdigest()
        return memo[i]
    kind = lambda k: [i for i, s in ents.items() if re.match(k + r'\s*\(', s)]                    # noqa: E731
    said = lambda k: collections.Counter(refs.sub(lambda m: m[1] or '#', ents[i]) for i in kind(k))  # noqa: E731
    out = {k: collections.Counter(full(i) for i in kind(e)) for k, e in
           (('faces', 'ADVANCED_FACE'), ('shells', 'CLOSED_SHELL'), ('places', 'ITEM_DEFINED_TRANSFORMATION'))}
    out['names'] = collections.Counter(re.search(quoted, ents[i])[0][1:-1].replace("''", "'")
                                       for k in ('MANIFOLD_SOLID_BREP', 'PRODUCT') for i in kind(k))
    out.update({k: said(e) for k, e in (('colours', 'COLOUR_RGB'),
                                        ('parts', 'NEXT_ASSEMBLY_USAGE_OCCURRENCE'))})
    out['header'] = re.sub(r"'\d{4}-\d\d-\d\dT[^']*'", "'T'", head)
    for i in ents:
        full(i)
    out['missing'] = sorted(missing)
    return out


def differences(a: dict, b: dict) -> list:
    out = []
    for k in a:
        if k == 'missing':
            out += [f'the new file refers to #{i}, which is not in it' for i in b[k][:3]]
        elif k != 'names' and a[k] != b[k]:
            out.append(f'{k} differ' if k == 'header' else
                       f'{k}: {str(list((a[k] - b[k]).elements())[:2])[:160]} -> {str(list((b[k] - a[k]).elements())[:2])[:160]}')
    return out


def name_faults(old: dict, new: dict, asked) -> list:
    """Names the app gave that the new file doesn't have whole, and garbled ones."""
    out = [f'the name {n!r} is not in the new file' for n in asked if n not in new]
    return out + [f'a garbled name: {n!r}' for n in new if n not in old and re.search('[\u0080-\u009f\ufffd]|[\u00c2\u00c3]', n)]


def occ(path) -> list:
    """[solids, faces, valid, volume, area, box] as OpenCASCADE reads it."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.STEPControl import STEPControl_Reader
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    reader = STEPControl_Reader()
    if int(reader.ReadFile(str(path))) != 1:
        return ['unread']
    reader.TransferRoots()
    shape, volume, area, n = reader.OneShape(), GProp_GProps(), GProp_GProps(), []
    BRepGProp.VolumeProperties_s(shape, volume)
    BRepGProp.SurfaceProperties_s(shape, area)
    for kind in (TopAbs_SOLID, TopAbs_FACE):
        found, x = 0, TopExp_Explorer(shape, kind)
        while x.More():
            found += 1
            x.Next()
        n.append(found)
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    return [*n, BRepCheck_Analyzer(shape).IsValid(), volume.Mass(), area.Mass(), list(box.Get())]


def occ_faults(a: list, b: list) -> list:
    if len(a) != 6 or len(b) != 6:
        return ['OpenCASCADE could not read it']
    out = [] if a[:2] == b[:2] else [f'solids and faces {a[:2]} -> {b[:2]}']
    out += [] if b[2] else ['the new shape is not valid']
    out += [f'{what} {x} -> {y}' for what, x, y in (('volume', a[3], b[3]), ('area', a[4], b[4]))
            if abs(x - y) > SAME * abs(x)]
    return out + ([] if max(abs(p - q) for p, q in zip(a[5], b[5])) <= SAME else ['the box moved'])


def occ_all(paths: list) -> list:
    """occ() of each, by the interpreter that has OCP."""
    py = os.environ.get('CCT_OCC_PYTHON') or sys.executable
    r = subprocess.run([py, __file__, '--occ'], input=json.dumps([str(p) for p in paths]), capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f'OpenCASCADE did not run ({py}): {r.stderr[-400:]}')
    return json.loads(r.stdout.splitlines()[-1])


def workers() -> int:
    sys.path.insert(0, str(ROOT / 'tests'))
    from cpu_cap import test_cpus
    return min(6, test_cpus())


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--new')
    ap.add_argument('--old')
    ap.add_argument('--make', help=argparse.SUPPRESS)
    ap.add_argument('--occ', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.make:
        make(a.make)
        return 0
    if a.occ:
        paths = json.load(sys.stdin)
        with ProcessPoolExecutor(workers()) as pool:
            print(json.dumps(list(pool.map(occ, paths))))
        return 0
    if not a.new:
        ap.error('--new is needed')
    sys.path.insert(0, str(ROOT))
    from exporters.small_step_pin import EXE
    exes = {'old': a.old or os.environ.get('SMALL_STEP_BIN') or EXE, 'new': a.new}
    for v, exe in exes.items():
        said = subprocess.run([exe, '--version'], capture_output=True, text=True)
        print(f'{v}: {(said.stdout or said.stderr).strip()} ({exe})', flush=True)
    with tempfile.TemporaryDirectory(prefix='pulley-step-', ignore_cleanup_errors=True) as tmp:
        outs = {v: Path(tmp, v) for v in exes}
        for v, exe in exes.items():
            outs[v].mkdir()
            subprocess.run([sys.executable, __file__, '--make', str(outs[v])], check=True,
                           env={**os.environ, 'SMALL_STEP_BIN': exe})
        A, B = (json.loads((outs[v] / 'got.json').read_text()) for v in exes)
        bad = [f'{n}: {x[1:3]} -> {B["got"][n][1:3]}' for n, x in A['got'].items() if x[1:3] != B['got'][n][1:3]]
        both = {n: x[0] for n, x in A['got'].items() if x[1] == B['got'][n][1] == 200}
        if not both:
            print('nothing compared')
            return 2
        files = {v: [outs[v] / f'{i}.step' for i in both.values()] for v in exes}
        size = {v: sum(p.stat().st_size for p in files[v]) for v in exes}
        same = sum(x.read_bytes() == y.read_bytes() for x, y in zip(files['old'], files['new']))
        with ProcessPoolExecutor(workers()) as pool:
            said = [list(pool.map(parse, files[v])) for v in exes]
        read = occ_all(files['old'] + files['new'])
        renamed = collections.Counter()
        for i, n in enumerate(both):
            bad += [f'{n}: {d}' for d in differences(said[0][i], said[1][i]) + occ_faults(read[i], read[len(both) + i])]
            a, b = said[0][i]['names'], said[1][i]['names']
            bad += [f'{n}: {f}' for f in name_faults(a, b, A['got'][n][3])]
            renamed.update(f'{gone} -> {new}' for gone, new in zip(sorted((a - b).elements()), sorted((b - a).elements())))
    print(f"{len(both)} of {len(A['got'])} files compared, {same} the same bytes; size {size['old']} -> {size['new']}; "
          f"made in {A['took']:.1f} -> {B['took']:.1f} s")
    if renamed:
        print(f'{sum(renamed.values())} names are new ones, such as: ' + '; '.join(n for n, _ in renamed.most_common(4)))
    print('\n'.join(bad) if bad else 'the same shapes, colours and places, and every name whole')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

"""compare_stl.py: every spoked design's STL and 3D view from an older commit and from this tree, cut at
up to nine heights: how far the outlines are apart, whether each file reads as closed, its triangles, and
the CPU time of each (asked twice, the faster kept).

    <python> tools/compare_stl.py --base <commit> [--limit 0.002]

The old code comes out of git into a temp folder. Exit 1 when a shape is past the limit, a file isn't
closed or a design's status changed; 2 when nothing was compared."""
import argparse
import io
import json
import os
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def designs() -> dict:
    base = dict(belt_height='10', bore='8', spokes_enabled='1', spokes_rim_depth='5', spokes_hub_od='24',
                hub_od='24', hub_height='8')
    out = {}
    for fam, pitch, teeth in (('HTD', '5M', '60'), ('GT', '3M', '80'), ('HTD', '8M', '120'), ('T', 'T5', '48'),
                              ('Imperial', 'XL', '40')):
        for n, w, h in ((3, '8', ''), (5, '6', '5'), (6, '5', '')):
            out[f'{fam}{pitch}_{teeth}_{n}x{w}h{h}'] = dict(base, family=fam, pitch=pitch, teeth=teeth,
                                                            spokes_count=str(n), spokes_width=w, spokes_height=h)
    thin, full = out['HTD5M_60_5x6h5'], out['HTD5M_60_3x8h']
    for k, v in dict(hex=dict(bore_shape='spline', spline_type='hex', spline_af='12.7'),
                     nut=dict(hub_screw_size='M3', hub_screw_dia='3.3', hub_screw_count='2', hub_captured_nut='1'),
                     flange=dict(flange_enabled='1', flange_3dprint='1'),
                     fillet=dict(spokes_fillet_tip='3', spokes_fillet_base='3'), thinrim=dict(spokes_rim_depth='1'),
                     wide=dict(clearance_height='6'), bighub=dict(spokes_hub_od='50', hub_od='30'),
                     nohub=dict(hub_height='0'), key=dict(hub_keyway_w='3', hub_keyway_h='1.4')).items():
        out['thin_' + k], out['full_' + k] = {**thin, **v}, {**full, **v}
    return out


def unpack(commit: str, folder):
    """The commit's files, from git."""
    data = subprocess.run(['git', 'archive', commit], cwd=ROOT, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter='data')


def make(tree: str, out: str):
    """In a process of its own: the tree's files into `out`, and t.json: name -> [status, CPU s, bytes]."""
    os.environ['QUEUE_DISABLED'] = '1'
    os.chdir(tree)
    sys.path.insert(0, tree)
    import app as A
    client, times, todo = A.app.test_client(), {}, designs()
    client.get('/download/stl', query_string=todo['full_hex'])               # the imports, once
    client.get('/api/preview-stl', query_string=todo['thin_hex'])
    for name, q in todo.items():
        for kind, path in (('stl', '/download/stl'), ('view', '/api/preview-stl')):
            took = []
            for query in (q, dict(q, print_extra='0.0')):                    # a second ask no cache answers
                t = time.process_time()
                r = client.get(path, query_string=query)
                took.append(time.process_time() - t)
            times[f'{name}.{kind}'] = [r.status_code, min(took), len(r.data)]
            Path(out, f'{name}.{kind}').write_bytes(r.data)
    Path(out, 't.json').write_text(json.dumps(times))


def load(path):
    import trimesh
    b = Path(path).read_bytes()
    n = int.from_bytes(b[80:84], 'little')
    return trimesh.load(io.BytesIO(b[:84 + 50 * n]), file_type='stl')        # the design's own data comes after


def cut(mesh, z):
    """The mesh's outline at `z`, holes left out (no networkx: trimesh's own needs it)."""
    import trimesh
    from shapely.geometry import Polygon
    from shapely.ops import linemerge
    segs = trimesh.intersections.mesh_plane(mesh, [0, 0, 1], [0, 0, z])[:, :, :2].round(5)
    lines, flat = linemerge([s.tolist() for s in segs if (s[0] != s[1]).any()]), Polygon()
    for ring in getattr(lines, 'geoms', [lines]):
        if not ring.is_ring:
            raise ValueError(f'an open cut at {z}')
        flat = flat.symmetric_difference(Polygon(ring).buffer(0))
    return flat


def measure(job) -> dict:
    import numpy as np
    name, a, b = job
    a, b = load(a), load(b)
    zs = np.unique(a.vertices[:, 2].round(3))
    levels = [(p + q) / 2 for p, q in zip(zs, zs[1:]) if q - p > 0.02]
    if len(levels) > 9:
        levels = [levels[int(i)] for i in np.linspace(0, len(levels) - 1, 9)]
    off = max([cut(a, z).boundary.hausdorff_distance(cut(b, z).boundary) for z in levels]
              + [float(np.abs(a.bounds - b.bounds).max())])
    return dict(name=name, off=off, volume=abs(a.volume / b.volume - 1), closed=(a.is_watertight, b.is_watertight),
                faces=(len(a.faces), len(b.faces)))


def verdict(rows, statuses, limit) -> list:
    """What is wrong: rows from measure(), statuses name -> (old, new)."""
    out = [f'{n}: status {a} -> {b}' for n, (a, b) in statuses.items() if a != b]
    out += [f"{r['name']}: {r['off']:.5f} mm apart (limit {limit})" for r in rows if not r['off'] <= limit]
    return out + [f"{r['name']}: not closed" for r in rows if not r['closed'][1]]


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('--base')
    ap.add_argument('--limit', type=float, default=0.002, help='mm')
    ap.add_argument('--make', nargs=2, metavar=('TREE', 'OUT'), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.make:
        make(*a.make)
        return 0
    if not a.base:
        ap.error('--base is needed')
    sys.path.insert(0, str(ROOT / 'tests'))
    from cpu_cap import test_cpus
    with tempfile.TemporaryDirectory(prefix='pulley-stl-', ignore_cleanup_errors=True) as tmp:
        old, outs = Path(tmp, 'tree'), {v: Path(tmp, v) for v in ('old', 'new')}
        for d in (old, *outs.values()):
            d.mkdir()
        unpack(a.base, old)
        for v, tree in (('old', old), ('new', ROOT)):                        # in turn: their times are compared
            subprocess.run([sys.executable, __file__, '--make', str(tree), str(outs[v])], check=True)
        A, B = (json.loads((outs[v] / 't.json').read_text()) for v in ('old', 'new'))
        both = [k for k in A if A[k][0] == B[k][0] == 200]
        with ProcessPoolExecutor(min(6, test_cpus())) as pool:
            rows = list(pool.map(measure, [(k, outs['old'] / k, outs['new'] / k) for k in both]))
    if not rows:
        print('nothing compared')
        return 2
    print(f"{len(rows)} of {len(A)} files compared; furthest apart {max(r['off'] for r in rows):.6f} mm; volume within "
          f"{max(r['volume'] for r in rows):.1e}; triangles {sum(r['faces'][0] for r in rows)} -> "
          f"{sum(r['faces'][1] for r in rows)}; open files {sum(not r['closed'][0] for r in rows)} -> "
          f"{sum(not r['closed'][1] for r in rows)}")
    for kind in ('stl', 'view'):
        t = [(A[k][1], B[k][1]) for k in both if k.endswith('.' + kind)]
        print(f'{kind}: CPU s, median {statistics.median(x for x, _ in t):.2f} -> {statistics.median(y for _, y in t):.2f}, '
              f'most {max(x for x, _ in t):.2f} -> {max(y for _, y in t):.2f}')
    bad = verdict(rows, {k: (A[k][0], B[k][0]) for k in A}, a.limit)
    print('\n'.join(bad) if bad else 'the same shapes, all closed')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())

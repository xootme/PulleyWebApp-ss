"""The standards' own pulley grooves, for tests/test_finished_groove.py. Uses NO app code: the numbers are
typed from ISO 5294:2012 (Table 2, Figure 2) and ISO 13050:2014 (Tables 14, 23, 32; Figures 11, 17, 24),
and the shapes are cut out by polygon rounding, not worked out as geometry/finished_groove.py does.

direct(fam, pit, n) -> (groove polygon inside the outside diameter, the pulley's centre at 0,0 and the
groove at +y; the outside radius), or None where the standard has no numbers."""
import math
from functools import lru_cache
from shapely.geometry import Polygon, Point
from shapely.ops import unary_union
Q = 96
# Table 14: from, to, Hg, X, R1, phi, R2
H = {'3M': (3, .381, [(10,13,1.190,.029,.991,15,.181),(14,25,1.179,.112,.889,9,.229),(26,80,1.219,.028,.927,8,.191),(81,200,1.234,.074,.925,4,.301)]),
     '5M': (5, .572, [(12,16,1.989,.307,1.265,10,.432),(17,25,2.009,.320,1.270,6,.508),(26,80,2.052,.081,1.438,2,.488),(81,200,2.056,.028,1.552,5,.569)]),
     '8M': (8, .686, [(22,27,3.295,0,2.675,11.3,.874),(28,89,3.604,0,2.629,7,1.024),(90,200,3.630,0,2.639,6.6,1.008)]),
     '14M': (14, 1.397, [(28,32,6.327,0,4.859,7.1,1.544),(33,36,6.328,0,4.834,5.2,1.613),(37,57,6.198,0,4.737,9.3,1.654),(58,89,6.198,0,4.669,8.9,1.902)]),
     '20M': (20, 2.159, [(32,45,8.649,.544,6.185,15,2.184),(46,100,8.661,.544,6.185,10,2.540)])}
# Table 23: from, to, GH, XA, XB, YB, K, rt
RP = {'3M': (3, .381, [(8,15,1.15,.39,4,.08,3.21,.28),(16,30,1.15,.40,4,0,3.285,.30),(31,999,1.20,.40,4,0,3.394,.40)]),
      '5M': (5, .570, [(10,21,2.06,.63,4,.06,1.79,.63),(22,999,2.06,.70,4,0,1.829,.50)]),
      '8M': (8, .686, [(22,27,3.47,.92,4,.11,.8477,.90),(28,999,3.47,.92,4,0,.8477,.95)]),
      '14M': (14, 1.397, [(28,999,6.04,1.64,4,0,.4799,1.60)]), '20M': (20, 2.160, [(30,999,8.50,2.50,4,0,.3490,2.42)])}
# Table 32: pitch, a = Y, from, Bg (an arc length), Hg, R1, R2, R4, R5
S = {'8M': (8, .686, 22, 5.20, 2.83, 5.30, .75, .40, 4.04), '14M': (14, 1.397, 28, 9.10, 4.95, 9.28, 1.31, .70, 7.07)}
# ISO 5294 Table 2: pitch, a, bw, hg, phi, rb max, rt   (H: rb may be up to 1.60; the app takes 1.35)
I = {'MXL': (2.032,.254,.84,.69,20,.25,.13), 'XL': (5.08,.254,1.32,1.65,25,.41,.64), 'L': (9.525,.381,3.05,2.67,20,1.19,1.17),
     'H': (12.7,.686,4.19,3.05,20,1.35,1.60), 'XH': (22.225,1.397,7.90,7.14,20,1.98,2.39), 'XXH': (31.75,1.524,12.17,10.31,20,3.96,3.18)}

def row(rows, n): return next((r[2:] for r in rows if r[0] <= n <= r[1]), None)
def mirror(right): return Polygon([(-x, y) for x, y in right] + right[::-1])          # right side, floor first
def disc(x, y, r): return Point(x, y).buffer(r, quad_segs=2048)

def finish(space, Ro, rt, rb=0):
    """A groove shape running past the outside diameter -> cut off there, floor corners rounded rb, tooth tips rounded rt."""
    space = space.simplify(1e-5)                              # GEOS's rounding fails on thousands of tiny edges
    if rb: space = space.buffer(-rb, quad_segs=Q).buffer(rb, quad_segs=Q)
    half = 1.2 * max(abs(space.bounds[0]), space.bounds[2]) + 2 * rt
    body = disc(0, 0, Ro).difference(space).simplify(1e-5)
    body = body.buffer(-rt, quad_segs=Q).buffer(rt, quad_segs=Q) if rt else body
    d = disc(0, 0, Ro).difference(body).buffer(-2e-4).buffer(2e-4)            # without the slivers the rounding leaves
    return max(getattr(d, 'geoms', [d]), key=lambda g: g.area)

def trapezoid(half, phi, top, y0=0):
    return mirror([(half, y0), (half + top * math.tan(math.radians(phi)), y0 + top)])

@lru_cache(None)
def direct(fam, pit, n):
    if fam == 'Imperial':
        p, a, bw, hg, ph, rb, rt = I[pit]; Ro = p * n / 2 / math.pi - a
        rb = min(rb, .999 * bw / 2 * math.tan(math.radians(45 + ph / 2)))          # rb is a maximum
        return finish(trapezoid(bw / 2, ph, 3 * hg, Ro - hg), Ro, rt, rb), Ro
    if fam == 'HTD':
        p, a, rows = H[pit]; r = row(rows, n)
        if not r: return None
        Hg, X, R1, ph, R2 = r; Ro = p * n / 2 / math.pi - a; ph = math.radians(ph); cy = Ro - Hg + R1
        arc = [(X + R1 * math.sin(t), cy - R1 * math.cos(t)) for t in [(math.pi / 2 - ph) * k / 400 for k in range(401)]]
        x, y = arc[-1]; return finish(mirror(arc + [(x + 2 * Hg * math.tan(ph), y + 2 * Hg)]), Ro, R2), Ro
    if fam == 'RPP':
        p, a, rows = RP[pit]; r = row(rows, n)
        if not r: return None
        GH, XA, XB, YB, K, rt = r; Ro = p * n / 2 / math.pi - a; t = math.atan2(YB, XB); c, s = math.cos(t), math.sin(t)
        par = [(XA + x * c - K * x * x * s, Ro - GH + x * s + K * x * x * c) for x in [math.sqrt(1.6 * GH / K) * k / 400 for k in range(401)]]
        return finish(mirror(par), Ro, rt), Ro
    if fam == 'STD' and pit in S:
        p, a, lo, Bg, Hg, R1, R2, R4, R5 = S[pit]
        if n < lo: return None
        Rp = p * n / 2 / math.pi; Ro = Rp - a; t = Bg / 2 / Rp; x, y = Rp * math.sin(t), Rp * math.cos(t)
        g = disc(-x, y, R1).intersection(disc(x, y, R1))
        top = Polygon([(-Bg, y), (Bg, y), (Bg, y + 2 * Hg), (-Bg, y + 2 * Hg)]).intersection(Polygon([(x - R1, y), (R1 - x, y), (R1 - x, y + 9 * Hg), (x - R1, y + 9 * Hg)]))
        return finish(unary_union([g, top]).difference(disc(0, Ro - Hg - R5, R5)), Ro, R2, R4), Ro

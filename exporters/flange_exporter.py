"""
flange_exporter.py
------------------
Generates STL bytes for timing-pulley flanges (3D-print and metal types)
by revolving 2D cross-section profiles around the Z axis.

3D-print flanges
    • Bottom: integrated solid attached to pulley bottom face.
    • Top:    separate solid displayed / downloaded independently.

Metal flanges
    • Top and bottom are always separate thin-shell solids (sheet metal).

Both types use the same _revolve_polygon() core; only the profiles differ.
"""
import math
from typing import List, Tuple

import numpy as np
import trimesh

from geometry.pulley_geometry import (
    PULLEY_SPECS, PROFILE_KEY_PREFIX,
    getOuterDiameter, getPitchDiameter,
)
from geometry.flange_geometry import (
    profile_3dprint,
    profile_metal,
    flange_inner_r_3dprint,
    flange_inner_r_3dprint_bottom,
    flange_inner_r_metal_top,
    flange_inner_r_metal_bottom,
)


# ---------------------------------------------------------------------------
# Core: solid of revolution from a closed 2D polygon in (r, Z)
# ---------------------------------------------------------------------------

def _revolve_polygon(
    profile: List[Tuple[float, float]],
    sections: int = 64,
) -> trimesh.Trimesh:
    """Revolve a closed 2D polygon in the r-Z plane 360° around the Z axis.

    Parameters
    ----------
    profile  : list of (r, z) tuples — closed polygon, last ≠ first.
    sections : number of angular slices.

    Returns a watertight trimesh.Trimesh solid.
    """
    profile = np.asarray(profile, dtype=float)
    n_pts = len(profile)
    n_sec = sections

    angles = np.linspace(0.0, 2.0 * math.pi, n_sec, endpoint=False)

    # ── Vertices: shape (n_sec * n_pts, 3)
    verts = []
    for a in angles:
        ca, sa = math.cos(a), math.sin(a)
        for r, z in profile:
            verts.append([r * ca, r * sa, z])
    verts = np.array(verts, dtype=float)

    def vid(s, p):
        return s * n_pts + p

    # ── Lateral faces (quads split into 2 triangles per polygon edge per slice)
    faces = []
    for s in range(n_sec):
        sn = (s + 1) % n_sec
        for p in range(n_pts):
            pn = (p + 1) % n_pts
            v0, v1 = vid(s, p), vid(s, pn)
            v2, v3 = vid(sn, p), vid(sn, pn)
            faces.append([v0, v2, v1])
            faces.append([v1, v2, v3])

    mesh = trimesh.Trimesh(
        vertices=verts,
        faces=np.array(faces, dtype=np.int32),
        process=False,
    )
    mesh.fix_normals()
    trimesh.repair.fill_holes(mesh)
    return mesh


# ---------------------------------------------------------------------------
# Bore-profile subtraction helper
# ---------------------------------------------------------------------------

# A flange whose inner edge is the bore is revolved this much smaller, and the
# bore profile then cut through it. Revolved exactly at the bore radius, its
# faceted inner wall and the (differently faceted) bore cutter left slivers,
# and the pulley + flange STL wasn't watertight. The bore that results is
# the cutter's, the same as the pulley's.
_BORE_OVERCUT = 0.3


def _open_for_ring(mesh, spline, face, printed=True):
    from exporters.step_exporter import _open_for_ring as _open
    return _open(mesh, spline, face, printed)


def _revolve_through_bore(profile, sections, bore_mm, flat_depth_mm=0.0, keyway_w_mm=0.0,
                          keyway_h_mm=0.0, spline=None, print_mm=0.0):
    """Revolve a flange profile and cut the bore profile through it. Profile
    points on the bore radius move _BORE_OVERCUT inward first, so the cutter
    alone makes the bore (see _BORE_OVERCUT)."""
    r_bore = bore_mm / 2.0
    if r_bore > _BORE_OVERCUT:
        profile = [(r - _BORE_OVERCUT if r <= r_bore + 1e-9 else r, z) for r, z in profile]
    mesh = _revolve_polygon(profile, sections)
    return _subtract_bore_profile(mesh, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline,
                                  print_mm=print_mm)


def _subtract_bore_profile(mesh, bore_mm, flat_depth_mm=0.0, keyway_w_mm=0.0, keyway_h_mm=0.0,
                           spline=None, print_mm=0.0):
    """Subtract the bore profile (circle + D-flat/keyway, or a spline) through a flange mesh.

    Uses _build_bore_2d from step_exporter as the single source of truth so the
    flange bore profile is guaranteed to match the pulley body's bore profile.
    """
    from exporters.step_exporter import _build_bore_2d
    bore_2d = _build_bore_2d(bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline=spline,
                             printed=True, print_mm=print_mm)
    if bore_2d is None:
        return mesh
    try:
        cutter = trimesh.creation.extrude_polygon(bore_2d, 510.0)
        cutter.apply_translation([0.0, 0.0, -255.0])
        result = trimesh.boolean.difference([mesh, cutter], engine='manifold')
        if result is not None and len(result.vertices) > 0:
            return result
    except Exception:
        pass
    return mesh


# Spec helpers
# ---------------------------------------------------------------------------

def _profile_key(family: str, pitch: str) -> str:
    return PROFILE_KEY_PREFIX.get(family, '') + pitch


def _pulley_radii(family: str, pitch: str, num_teeth: int,
                  clearance_mm: float = 0.0, print_extra_mm: float = 0.0):
    """Return (R_tooth_OD, R_groove_bottom, tooth_ht) for the given pulley."""
    key  = _profile_key(family, pitch)
    spec = PULLEY_SPECS[key]
    pld  = spec.get('pitch_line_diff', spec.get('pitchLineDiff', 0.0))
    th   = spec['tooth_ht']
    od   = getOuterDiameter(num_teeth, spec['pitch'], pld + print_extra_mm - clearance_mm)
    R_OD = od / 2.0
    return R_OD, R_OD - th, th


# ---------------------------------------------------------------------------
# 3D-print flange STL
# ---------------------------------------------------------------------------

def generate_3dprint_flange_stl(
    family: str,
    pitch: str,
    num_teeth: int,
    bore_mm: float,
    belt_height_mm: float,
    clearance_mm: float = 0.0,
    print_extra_mm: float = 0.0,
    # Flange params
    flange_angle_deg: float = 15.0,
    rim_radius_mm: float = 3.0,
    flange_height_mm: float = 1.5,
    which: str = 'top',            # 'top' | 'bottom' | 'both'
    # Hub / spoke params for inner-radius determination
    hub_od_mm: float = 0.0,
    spokes_enabled: bool = False,
    spoke_hub_od_mm: float = 0.0,
    rim_depth_mm: float = 0.0,
    sections: int = 64,
    # Nub params (top flange only; ignored for bottom)
    nubs_enabled: bool = False,
    nub_count: int = 4,
    nub_dia_mm: float = 3.0,
    nub_height_mm: float = 2.0,
    nub_allowance_mm: float = 0.2,
    # Bore profile
    flat_depth_mm: float = 0.0,
    keyway_w_mm: float = 0.0,
    keyway_h_mm: float = 0.0,
    spline=None,
) -> bytes:
    """Return binary STL of one or both 3D-print flanges.

    ``which`` controls what is returned:
      'top'    → separate top flange solid (positioned at Z=belt_height_mm).
      'bottom' → bottom flange solid (integrated at Z=0, growing downward).
      'both'   → union of both (for preview purposes).

    When ``nubs_enabled`` is True and ``which`` is 'top', nub pins are unioned
    onto the bottom face of the top flange.
    """
    R_OD, _R_gb, tooth_ht = _pulley_radii(family, pitch, num_teeth, clearance_mm, print_extra_mm)
    # Use rim boundary (R_OD - tooth_ht) as tooth reference when spokes enabled
    R_tr = R_OD - tooth_ht
    r_tooth_ref = R_tr if spokes_enabled else R_OD

    r_inner_bot = flange_inner_r_3dprint_bottom(bore_mm, spokes_enabled, spoke_hub_od_mm,
                                                r_tooth_OD=r_tooth_ref, rim_depth_mm=rim_depth_mm)

    # Flange ID must be at the rim boundary (spoke outer edge) when spokes enabled
    if spokes_enabled and rim_depth_mm > 0.0:
        r_inner = R_tr - rim_depth_mm
    else:
        r_inner = flange_inner_r_3dprint(bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                                         r_tooth_OD=R_OD, rim_depth_mm=rim_depth_mm)

    rim_radius_mm    = max(0.5, rim_radius_mm)
    flange_height_mm = max(0.1, flange_height_mm)
    angle_deg        = max(8.0, min(25.0, flange_angle_deg))

    # Adaptive sections: target ~3 mm chord on the outer radius; cap at caller's sections.
    sections = max(32, min(sections, round(2 * math.pi * R_OD / 3.0)))

    # The flange flares from the tooth tips (R_OD) whatever the spokes: the
    # spokes only move its inner edge (r_tooth_ref, the groove bottom, above).
    prof     = profile_3dprint(r_inner,     R_OD, rim_radius_mm, angle_deg, flange_height_mm)
    prof_bot = profile_3dprint(r_inner_bot, R_OD, rim_radius_mm, angle_deg, flange_height_mm)

    meshes = []

    if which in ('top', 'both'):
        # the bore's own shape through it where its hole is the bore (no hub /
        # spokes): a spline's or a key's slots go on through, as the bottom's
        top_mesh = _revolve_through_bore(prof, sections, bore_mm, flat_depth_mm, keyway_w_mm,
                                         keyway_h_mm, spline, print_mm=print_extra_mm)
        top_mesh = _open_for_ring(top_mesh, spline, 'top')

        if nubs_enabled:
            nub_h   = max(1.0, min(nub_height_mm, belt_height_mm / 3.0))
            r_pin   = max(0.1, (nub_dia_mm - nub_allowance_mm) / 2.0)
            nub_pin_h = max(0.1, nub_h - nub_allowance_mm)
            r_nub   = _nub_circle_radius(R_OD, tooth_ht, nub_dia_mm)
            r_spoke_inner = spoke_hub_od_mm / 2.0 if (spokes_enabled and spoke_hub_od_mm > 0.0) else 0.0
            # Use rim boundary (R_OD - tooth_ht - rim_depth), not R_OD - rim_depth
            r_spoke_outer = ((R_OD - tooth_ht) - rim_depth_mm) if (spokes_enabled and rim_depth_mm > 0.0) else 0.0
            nub_cyls = []
            # Embed nubs 0.5 mm into the flange body so the Boolean union has no
            # coplanar face at Z=0, which would produce degenerate spike triangles.
            _NUB_EMBED = 0.5
            for x, y in _nub_xy(nub_count, r_nub):
                cyl_h = nub_pin_h + _NUB_EMBED
                cyl = trimesh.creation.cylinder(radius=r_pin, height=cyl_h, sections=16)
                # Span Z = -nub_pin_h to Z = +_NUB_EMBED
                cyl.apply_translation([x, y, (_NUB_EMBED - nub_pin_h) / 2.0])
                nub_cyls.append(cyl)
            if nub_cyls:
                try:
                    top_mesh = trimesh.boolean.union([top_mesh] + nub_cyls, engine='manifold')
                    clip_h = nub_pin_h + 2.0
                    # Clip nubs at flange ID — use spoke rim boundary if spokes active,
                    # else r_inner (the plain flange ID).  Always applied so nubs never
                    # protrude through the inner face of the flange ring.
                    clip_id = r_spoke_outer if r_spoke_outer > 0.0 else r_inner
                    if r_nub - r_pin < clip_id:
                        clip = trimesh.creation.cylinder(radius=clip_id, height=clip_h, sections=64)
                        clip.apply_translation([0.0, 0.0, -nub_pin_h / 2.0])
                        top_mesh = trimesh.boolean.difference([top_mesh, clip], engine='manifold')
                    # Clip at spoke inner rim (hub boss surface) only if nubs extend into spoke hub
                    if r_spoke_inner > 0.0 and (r_nub - r_pin) <= r_spoke_inner:
                        clip = trimesh.creation.cylinder(radius=r_spoke_inner, height=clip_h, sections=64)
                        clip.apply_translation([0.0, 0.0, -nub_pin_h / 2.0])
                        top_mesh = trimesh.boolean.difference([top_mesh, clip], engine='manifold')
                except Exception:
                    pass  # fall back to flange without nubs

        top_mesh.apply_translation([0.0, 0.0, belt_height_mm])
        meshes.append(top_mesh)

    if which in ('bottom', 'both'):
        bot_mesh = _revolve_through_bore([(r, -z) for r, z in prof_bot], sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
        meshes.append(_open_for_ring(bot_mesh, spline, 'bottom'))

    if len(meshes) == 1:
        result = meshes[0]
    else:
        result = trimesh.boolean.union(meshes, engine='manifold')

    return result.export(file_type='stl')


# ---------------------------------------------------------------------------
# Metal flange STL
# ---------------------------------------------------------------------------

def generate_metal_flange_stl(
    family: str,
    pitch: str,
    num_teeth: int,
    bore_mm: float,
    belt_height_mm: float,
    clearance_mm: float = 0.0,
    print_extra_mm: float = 0.0,
    # Flange params
    flange_angle_deg: float = 15.0,
    rim_radius_mm: float = 3.0,
    plate_height_mm: float = 1.0,
    bend_radius_mm: float = 0.0,   # 0 → default to 1.5 * plate_height
    which: str = 'top',            # 'top' | 'bottom' | 'both'
    # Hub / spoke params
    hub_od_mm: float = 0.0,
    spokes_enabled: bool = False,
    spoke_hub_od_mm: float = 0.0,
    rim_depth_mm: float = 0.0,
    sections: int = 64,
    flat_depth_mm: float = 0.0,
    keyway_w_mm: float = 0.0,
    keyway_h_mm: float = 0.0,
    spline=None,
) -> bytes:
    """Return binary STL of a metal flange plate.

    ``which='top'`` produces the upper plate (positioned above belt_height_mm).
    ``which='bottom'`` produces the lower plate (positioned below Z=0).
    ``which='both'`` produces both plates concatenated (no union — they don't intersect).
    """
    R_OD, _R_gb, _th = _pulley_radii(family, pitch, num_teeth, clearance_mm, print_extra_mm)

    if bend_radius_mm <= 0.0:
        bend_radius_mm = 1.5 * plate_height_mm

    angle_deg  = max(8.0, min(25.0, flange_angle_deg))
    plate_t    = max(0.3, plate_height_mm)
    rim_mm     = max(0.5, rim_radius_mm)

    # Clamp bend_radius to < rim_radius (can't exceed the reach of the flange)
    bend_mm = min(bend_radius_mm, rim_mm * 0.8)

    # Adaptive sections: target ~3 mm chord on the outer radius; cap at caller's sections.
    sections = max(32, min(sections, round(2 * math.pi * R_OD / 3.0)))

    if which == 'both':
        r_inner_top = flange_inner_r_metal_top(bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                                               r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)
        prof_top = profile_metal(r_inner_top, R_OD, rim_mm, angle_deg, plate_t, bend_mm)
        top_mesh = _revolve_through_bore(prof_top, sections, bore_mm, flat_depth_mm, keyway_w_mm,
                                         keyway_h_mm, spline, print_mm=print_extra_mm)
        top_mesh = _open_for_ring(top_mesh, spline, 'top', printed=False)
        top_mesh.apply_translation([0.0, 0.0, belt_height_mm])

        r_inner_bot = flange_inner_r_metal_bottom(bore_mm, spokes_enabled, spoke_hub_od_mm,
                                                  r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)
        prof_bot = profile_metal(r_inner_bot, R_OD, rim_mm, angle_deg, plate_t, bend_mm)
        prof_bot_flipped = [(r, -z) for r, z in prof_bot]
        bot_mesh = _revolve_through_bore(prof_bot_flipped, sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
        bot_mesh = _open_for_ring(bot_mesh, spline, 'bottom', printed=False)

        result = trimesh.util.concatenate([top_mesh, bot_mesh])
        return result.export(file_type='stl')

    if which == 'top':
        r_inner = flange_inner_r_metal_top(bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                                           r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)
    else:
        r_inner = flange_inner_r_metal_bottom(bore_mm, spokes_enabled, spoke_hub_od_mm,
                                              r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)

    prof = profile_metal(r_inner, R_OD, rim_mm, angle_deg, plate_t, bend_mm)

    if which == 'top':
        mesh = _revolve_through_bore(prof, sections, bore_mm, flat_depth_mm, keyway_w_mm,
                                     keyway_h_mm, spline, print_mm=print_extra_mm)
        mesh = _open_for_ring(mesh, spline, 'top', printed=False)
        mesh.apply_translation([0.0, 0.0, belt_height_mm])
    else:
        prof_flipped = [(r, -z) for r, z in prof]
        mesh = _revolve_through_bore(prof_flipped, sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
        mesh = _open_for_ring(mesh, spline, 'bottom', printed=False)

    return mesh.export(file_type='stl')


# ---------------------------------------------------------------------------
# Nub / socket geometry helpers (3D-print flange, top_separate mode only)
# ---------------------------------------------------------------------------

def _nub_circle_radius(r_tooth_OD: float, tooth_ht: float, nub_dia_mm: float) -> float:
    """Radius of the circle on which nub/socket centers sit.

    Rule: nub outer edge at R_groove_bottom − min(tooth_ht, 3 mm), so:
        r_nub_centre = R_groove_bottom − min(tooth_ht, 3 mm) − nub_dia / 2

    Any nub material that falls inside the bore/hub/spoke boundary is clipped
    naturally by the bore geometry; no adjustment to the centre is needed.
    """
    r_groove_bottom = r_tooth_OD - tooth_ht
    margin = min(tooth_ht, 3.0)
    nub_outer_edge = r_groove_bottom - margin
    return nub_outer_edge - nub_dia_mm / 2.0


def _nub_xy(nub_count: int, r_nub_circle: float) -> list:
    """Return [(x, y), ...] for each nub centre."""
    return [
        (r_nub_circle * math.cos(2.0 * math.pi * i / nub_count),
         r_nub_circle * math.sin(2.0 * math.pi * i / nub_count))
        for i in range(nub_count)
    ]


def build_socket_meshes(
    fp: dict,
    family: str,
    pitch: str,
    num_teeth: int,
    bore_mm: float,
    belt_height_mm: float,
    clearance_mm: float = 0.0,
    print_extra_mm: float = 0.0,
    hub_od_mm: float = 0.0,
    spokes_enabled: bool = False,
    spoke_hub_od_mm: float = 0.0,
    rim_depth_mm: float = 0.0,
    spoke_height_mm: float = 0.0,
    sections: int = 16,
) -> list:
    """Return trimesh cylinder meshes for the socket holes in the pulley top face.

    Subtract these from the pulley body with trimesh.boolean.difference to create
    the cavities that receive the top-flange nubs.

    Returns [] when nubs are not active or conditions aren't met.
    """
    if not (fp.get('nubs_enabled') and fp.get('flange_3dprint') and fp.get('top_separate')):
        return []

    R_OD, _R_gb, tooth_ht = _pulley_radii(family, pitch, num_teeth, clearance_mm, print_extra_mm)
    nub_dia = fp['nub_dia_mm']
    # Socket depth uses the SAME clamped nub height as the pin (build_3dprint_flange:
    # min 1 mm, max belt/3). The socket is cut to this full depth; the printed pin is
    # then nub_allowance SHORTER (see nub_pin_h there), so the nub seats with a
    # clearance gap at the bottom and the flange sits flush on the rim.
    nub_h   = max(1.0, min(fp['nub_height_mm'], belt_height_mm / 3.0))
    r_nub = _nub_circle_radius(R_OD, tooth_ht, nub_dia)
    # Socket is nominal nub_dia; pin is undersized by allowance for clearance fit
    r_socket = nub_dia / 2.0

    # Clip sockets at the hub boss boundary so they don't cut into bore material
    r_spoke_inner = (spoke_hub_od_mm / 2.0
                     if (spokes_enabled and spoke_hub_od_mm > 0.0)
                     else 0.0)

    # Socket depth = the nub height, independent of spoke height. The crescent
    # clip (below) keeps the pocket inside the full-height rim ring and opens it to
    # the void along its inner edge at the top, so the socket never needs to be
    # deepened to the recess floor — the nub must seat against a floor exactly
    # nub_height below the top face regardless of how tall the spokes are.
    cut_depth  = nub_h
    # The cutting cylinder must extend clearly above AND below the pocket so
    # manifold has no topological ambiguity (tall upward extension penetrates the
    # top face from outside so manifold opens the face rather than capping it).
    cut_bottom = belt_height_mm - cut_depth
    cut_top    = belt_height_mm + 20.0    # 20 mm above belt face
    cut_h      = cut_top - cut_bottom
    cut_z      = (cut_top + cut_bottom) / 2.0

    # Build all socket cylinders first (no per-cylinder booleans yet)
    cyls = []
    for x, y in _nub_xy(fp['nub_count'], r_nub):
        cyl = trimesh.creation.cylinder(radius=r_socket, height=cut_h, sections=sections)
        cyl.apply_translation([x, y, cut_z])
        cyls.append(cyl)

    # Crescent clip (match the STEP). On a spoked pulley the rim ring is solid
    # only at radius >= the spoke-void rim (tooth_root - rim_depth); inside it is
    # the recessed web/void. small_step clips every socket whose inner edge dips
    # below that boundary to a thin crescent pocket in the SOLID rim ring (the
    # spoke/web interior is left intact and fused to the void). Subtracting the
    # whole socket cylinder instead would bite deep into the spoke (over a spoke)
    # or scallop into the void (over a gap) — reading as a "full circle" that does
    # not match the STEP's thin crescent. So we replicate the STEP's clip here.
    #
    # CRITICAL: derive the rim radius from the SAME tooth-root outline the pulley
    # mesh uses (generate_pulley_stl: min |outline| - rim_depth), NOT the
    # _pulley_radii estimate (R_OD - tooth_ht), which sits ~0.1–0.7 mm outside the
    # true rim and leaves an uncut sliver between the crescent and the void (the
    # "ribbon"). Clip a hair (0.2 mm) INSIDE the true rim so the crescent always
    # reaches into the void boundary with no wall.
    rim_radius = 0.0
    if spokes_enabled and rim_depth_mm > 0.0:
        try:
            from exporters.step_exporter import _build_outline_points  # deferred: avoid import cycle
            _outline, _, _ = _build_outline_points(
                family, pitch, num_teeth, clearance_mm, 0.0, print_extra_mm)
            _R_tr = min(math.hypot(px, py) for px, py in _outline)
            rim_radius = _R_tr - rim_depth_mm
        except Exception:
            rim_radius = (R_OD - tooth_ht) - rim_depth_mm   # fall back to the estimate

    if rim_radius > 0.0 and (r_nub - r_socket) < rim_radius:
        clip_r = max(rim_radius - 0.2, 0.0)   # thin crescent in the rim ring, opens to void
    elif r_spoke_inner > 0.0 and (r_nub - r_socket) < r_spoke_inner:
        clip_r = r_spoke_inner   # safety: keep sockets out of the hub boss
    else:
        clip_r = 0.0

    # Above the belt face, keep the cutters out of the hub (the STEP cuts each
    # socket only up to the belt face): on a small pulley the nub circle can
    # overlap the hub, and a cutter reaching 20 mm up carved the hub away.
    R_hub = hub_od_mm / 2.0

    def _off_hub(meshes):
        if R_hub <= bore_mm / 2.0 or not meshes:
            return meshes
        try:
            hub = trimesh.creation.cylinder(radius=R_hub, height=cut_top - belt_height_mm + 2.0,
                                            sections=96)
            hub.apply_translation([0.0, 0.0, (belt_height_mm + cut_top + 2.0) / 2.0])
            both = (trimesh.boolean.union(meshes, engine='manifold')
                    if len(meshes) > 1 else meshes[0])
            kept = trimesh.boolean.difference([both, hub], engine='manifold')
            return [kept] if len(kept.vertices) > 0 else []
        except Exception:
            return meshes

    # One clip cylinder for every socket: union all sockets, then one difference.
    if clip_r > 0.0 and cyls:
        try:
            inner_clip = trimesh.creation.cylinder(
                radius=clip_r, height=cut_h + 2.0, sections=96)
            inner_clip.apply_translation([0.0, 0.0, cut_z])
            sockets_union = (trimesh.boolean.union(cyls, engine='manifold')
                             if len(cyls) > 1 else cyls[0])
            clipped = trimesh.boolean.difference([sockets_union, inner_clip], engine='manifold')
            # If a socket sat entirely inside the void (mis-placed nub), the clip
            # removes it — nothing to cut, so drop the empty mesh.
            return _off_hub([clipped] if len(clipped.vertices) > 0 else [])
        except Exception:
            pass  # fall through and return unclipped cylinders
    return _off_hub(cyls)


# ---------------------------------------------------------------------------
# Print support ribs (integrated top-flange mode only)
# ---------------------------------------------------------------------------

# How far every print support stands from the part's vertical faces: the ribs'
# tips from the teeth, the grid's outline wall from the bore, flange, spoke
# openings and hub (the owner, 2026-10-08: fixed, not a setting).
_SUPPORT_SIDE_GAP = 1.0


def _build_buttress_mesh(
    r_ti: float, z_ti: float,    # inner tip: (R_OD + 1 mm, underside there - air_gap)
    r_to: float, z_to: float,    # outer tip: (r_outer, angled_underside - air_gap)
    r_tube: float,               # tube inner radius (r_outer + 1mm); outer face is flush here
    z_bed: float,                # bed level (tube bottom)
    hw_tip: float, hw_base: float,
    theta: float,
) -> trimesh.Trimesh:
    """Flying-buttress rib whose outer vertical face is flush with the support tube.

    Cross-section in r-Z (quadrilateral A-B-C-D):
      A = (r_ti,   z_ti)   inner tip (under angled flange, air gap included)
      B = (r_to,   z_to)   outer tip (under angled flange, air gap included)
      C = (r_tube, z_to)   tube top  (1mm step outward from B at the same height)
      D = (r_tube, z_bed)  tube base (bed level)

    The outer face C-D is vertical and co-planar with the tube inner face.
    The inner face A-D is the printable slope (~25 deg from vertical for typical geometry).
    """
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)

    def tr(r, tang, z):
        return [r * cos_t - tang * sin_t, r * sin_t + tang * cos_t, z]

    v = [
        tr(r_ti,   -hw_tip,  z_ti),   # 0 A-left  inner tip
        tr(r_ti,   +hw_tip,  z_ti),   # 1 A-right
        tr(r_to,   -hw_tip,  z_to),   # 2 B-left  outer tip
        tr(r_to,   +hw_tip,  z_to),   # 3 B-right
        tr(r_tube, -hw_base, z_to),   # 4 C-left  tube top (same z as B)
        tr(r_tube, +hw_base, z_to),   # 5 C-right
        tr(r_tube, -hw_base, z_bed),  # 6 D-left  tube base / bed
        tr(r_tube, +hw_base, z_bed),  # 7 D-right
    ]
    f = [
        [0, 2, 1], [1, 2, 3],  # top face A-B (air gap side, under flange)
        [2, 4, 3], [3, 4, 5],  # step face B-C (1mm horizontal shelf to tube)
        [4, 6, 5], [5, 6, 7],  # outer vertical face C-D (tube inner surface)
        [0, 1, 6], [1, 7, 6],  # inner face A-D (printable slope)
        [0, 4, 2], [0, 6, 4],  # left tang side
        [1, 3, 5], [1, 5, 7],  # right tang side
    ]
    m = trimesh.Trimesh(vertices=v, faces=f, process=False)
    m.fix_normals()
    return m


def build_support_ribs(
    fp: dict,
    family: str,
    pitch: str,
    num_teeth: int,
    bore_mm: float,
    belt_height_mm: float,
    clearance_mm: float = 0.0,
    print_extra_mm: float = 0.0,
) -> list:
    """Return trimesh objects for flying-buttress supports + bed tube.

    Geometry
    --------
    A thin-walled vertical tube sits on the bed 1mm outside the lower flange
    outer edge (r = R_OD + rim_r + 1mm).  The tube extends from the bed up to
    the height of the upper flange outer rim.

    Each rib's tip stands _SUPPORT_SIDE_GAP (1 mm) out from the tooth tips,
    so no rib touches the teeth.

    Each rib has a vertical outer face flush with the tube inner face, so both
    the rib top (at flange level) and rib bottom (at bed level) merge into the
    tube.  The rib inner face slopes at ~25 deg from vertical (self-supporting).

    Returns [] when supports are not enabled or conditions are not met.
    """
    if not (fp.get('supports_enabled')
            and fp.get('flange_3dprint')
            and not fp.get('top_separate', True)):
        return []

    try:
        R_OD, _, _ = _pulley_radii(family, pitch, num_teeth, clearance_mm, print_extra_mm)
        rim_r     = max(0.5, fp['rim_radius_mm'])
        angle_deg = max(8.0, min(25.0, fp['flange_angle_deg']))
        angle_rad = math.radians(angle_deg)
        z_angled  = rim_r * math.tan(angle_rad)
        f_h       = max(0.1, fp['flange_height_mm'])

        nozzle_dia  = max(0.1, float(fp.get('support_nozzle_dia',  0.4)))
        max_spacing = max(1.0, float(fp.get('support_max_spacing', 10.0)))
        air_gap     = max(0.0, float(fp.get('support_air_gap',     0.2)))

        r_outer = R_OD + rim_r   # outer rim of upper flange

        # the rib's tip stands _SUPPORT_SIDE_GAP clear of the tooth tips, so it never touches the
        # teeth (the owner, 2026-10-08); its top follows the flange's underside, which rises from
        # the tooth tips on, so the air gap is even (the owner, 2026-12-25)
        r_tip = min(R_OD + _SUPPORT_SIDE_GAP, r_outer - nozzle_dia)
        z_ti  = belt_height_mm + max(0.0, r_tip - R_OD) * math.tan(angle_rad) - air_gap
        z_to  = belt_height_mm + z_angled - air_gap # angled outer underside (air gap in)
        z_bed = -f_h                                # bed level = bottom of lower flange

        if z_ti <= z_bed:
            return []

        # Tube sits 1mm outside lower flange outer edge, spans bed to flange rim height
        r_tube     = r_outer + 1.0
        tube_h     = z_to - z_bed           # from bed up to upper flange rim level
        tube_outer = r_tube + nozzle_dia
        tube_sections = max(64, round(2.0 * math.pi * tube_outer / 3.0))
        tube_mesh = _revolve_polygon([
            (r_tube,      0.0),
            (tube_outer,  0.0),
            (tube_outer,  tube_h),
            (r_tube,      tube_h),
        ], sections=tube_sections)
        tube_mesh.apply_translation([0.0, 0.0, z_bed])

        # Two 1mm slits at 0° and 180° — always between ribs (ribs start at π/n_ribs)
        # Each slit is a tall thin box that cuts through the full tube wall
        slit_w = 1.0
        slit_d = nozzle_dia + 2.0          # deeper than wall to guarantee clean cut
        slit_h = tube_h + 2.0              # taller than tube for clean top/bottom cuts
        r_mid  = r_tube + nozzle_dia / 2.0 # radial midpoint of tube wall
        z_mid  = z_bed + tube_h / 2.0
        slit_0   = trimesh.creation.box(extents=[slit_d, slit_w, slit_h])
        slit_0.apply_translation([ r_mid, 0.0, z_mid])
        slit_180 = trimesh.creation.box(extents=[slit_d, slit_w, slit_h])
        slit_180.apply_translation([-r_mid, 0.0, z_mid])
        slit_union = trimesh.boolean.union([slit_0, slit_180], engine='manifold')
        tube_mesh  = trimesh.boolean.difference([tube_mesh, slit_union], engine='manifold')

        hw_tip  = nozzle_dia / 2.0  # breakaway tip: 1x nozzle wide (tangential)
        hw_base = nozzle_dia        # tube contact: 2x nozzle wide

        # Rib count: multiple of 4, offset from cardinal angles
        n_raw  = math.ceil(2.0 * math.pi * r_outer / max_spacing)
        n_ribs = max(4, int(math.ceil(n_raw / 4.0)) * 4)
        start_angle = math.pi / n_ribs

        meshes = [tube_mesh]
        for k in range(n_ribs):
            theta = start_angle + k * 2.0 * math.pi / n_ribs
            meshes.append(_build_buttress_mesh(
                r_tip, z_ti, r_outer, z_to, r_tube, z_bed, hw_tip, hw_base, theta,
            ))
        return meshes
    except Exception:
        return []


def build_center_supports(
    fp: dict,
    *,
    bore_reach_mm: float,
    r_hub_mm: float,
    r_rim_mm: float,
    face_height_mm: float,
    web_height_mm: float,
    spoke_count: int,
    spoke_width_mm: float,
    fillet_tip_mm: float = 0.0,
    fillet_base_mm: float = 0.0,
) -> list:
    """Grid supports under the middle of a spoked pulley printed with its
    flanges in place (the owner, 2026-10-05).

    The pulley stands on its bottom flange, which is a ring from the spoke
    rim's inner face outwards, so the hub and the spoke web hang one flange
    height (more for a web shorter than the face, which is centred) above the
    bed. Under each — the hub ring, then the web less its openings — this
    stands a grid of walls one nozzle wide, at most `support_max_spacing`
    apart, with an outline so a narrow ring is never missed; each stops
    `support_air_gap` below the part, so it breaks away. The outline is a wall
    _SUPPORT_SIDE_GAP (1 mm) clear of every vertical face — the bore, the
    bottom flange's inner edge, the spoke openings and, where the web is
    shorter than the face, the hub's side above the web's grid — and the
    hatch stops at it, so no support touches a vertical face (the owner,
    2026-10-08). Each grid stands on a solid
    adhesion layer one layer thick (a layer is half the nozzle diameter),
    covering the grid's whole area, so the thin walls have a first layer to
    hold the bed (the owner, 2026-10-06).

    r_rim_mm is the spoke rim's inner face (= the bottom flange's inner
    edge), r_hub_mm the spoke hub; z = 0 is the pulley body's underside and
    the bed is at -flange height (as build_support_ribs). Returns [] when
    supports are off, the top flange is a separate part, or nothing hangs.
    """
    if not (fp.get('supports_enabled') and fp.get('flange_3dprint')
            and not fp.get('top_separate', True)) or spoke_count <= 0:
        return []
    from shapely.geometry import MultiPolygon, Point, Polygon, box
    from shapely.ops import unary_union
    from exporters.png_exporter import _spoke_void_polygons

    t = max(0.1, float(fp.get('support_nozzle_dia', 0.4)))
    s = max(1.0, float(fp.get('support_max_spacing', 10.0)))
    gap = max(0.0, float(fp.get('support_air_gap', 0.2)))
    z_bed = -max(0.1, float(fp.get('flange_height_mm', 1.5)))
    pad_h = t / 2.0                                 # one layer: half the nozzle
    web_h = min(web_height_mm, face_height_mm) if web_height_mm > 0 else face_height_mm
    z_web = (face_height_mm - web_h) / 2.0          # the web's underside (it is centred)

    side = max(_SUPPORT_SIDE_GAP, gap)              # clear of every vertical face

    keep = Point(0, 0).buffer(r_rim_mm - side, resolution=96).difference(
        Point(0, 0).buffer(bore_reach_mm + side, resolution=96))
    voids = [Polygon(v).buffer(0) for v in _spoke_void_polygons(
        r_hub_mm, r_rim_mm, spoke_count, spoke_width_mm,
        fillet_tip_mm=fillet_tip_mm, fillet_base_mm=fillet_base_mm) if len(v) >= 3]
    if voids:
        keep = keep.difference(unary_union(voids).buffer(side, resolution=32))
    hub = keep.intersection(Point(0, 0).buffer(r_hub_mm, resolution=96))
    # a web shorter than the face leaves the hub's side bare between the two
    # undersides: the web's (taller) grid keeps clear of it too
    web = keep.difference(Point(0, 0).buffer(
        r_hub_mm + (side if z_web > 1e-6 else 0.0), resolution=96))
    regions = [(hub, 0.0 - gap), (web, z_web - gap)] if z_web > 1e-6 else \
              [(unary_union([hub, web]), 0.0 - gap)]

    meshes = []
    for region, z_top in regions:
        if region.is_empty or z_top - z_bed < 0.2:
            continue
        inset = region.buffer(-t / 2.0)
        if inset.is_empty:
            continue
        x0, y0, x1, y1 = region.bounds
        lines = [box(x - t / 2, y0 - 1, x + t / 2, y1 + 1)
                 for x in _grid_positions(x0, x1, s)] + \
                [box(x0 - 1, y - t / 2, x1 + 1, y + t / 2) for y in _grid_positions(y0, y1, s)]
        walls = unary_union(lines).intersection(region)
        outline = region.difference(inset.buffer(-t / 2.0)) if not inset.buffer(-t / 2.0).is_empty else region
        shape = unary_union([walls, outline]).intersection(region)
        polys = list(shape.geoms) if isinstance(shape, MultiPolygon) else \
            [g for g in getattr(shape, 'geoms', [shape]) if isinstance(g, Polygon)]
        for p in polys:
            if p.area < 1e-4:
                continue
            m = trimesh.creation.extrude_polygon(p, z_top - z_bed)
            m.apply_translation([0.0, 0.0, z_bed])
            meshes.append(m)
        # the adhesion layer under it: the grid's whole area, one layer thick
        pads = list(region.geoms) if hasattr(region, 'geoms') else [region]
        for p in pads:
            if isinstance(p, Polygon) and p.area >= 1e-4:
                m = trimesh.creation.extrude_polygon(p, min(pad_h, z_top - z_bed))
                m.apply_translation([0.0, 0.0, z_bed])
                meshes.append(m)
    return meshes


def _grid_positions(lo: float, hi: float, spacing: float) -> list:
    """Wall positions across [lo, hi], centred, at most `spacing` apart."""
    n = max(1, math.ceil((hi - lo) / spacing))
    step = (hi - lo) / n
    return [lo + step * (k + 0.5) for k in range(n)] if n > 1 else [(lo + hi) / 2.0]


# ---------------------------------------------------------------------------
# Preview helper — returns trimesh objects (not bytes) for 3D viewer
# ---------------------------------------------------------------------------

def build_flange_meshes(
    fp: dict,
    family: str,
    pitch: str,
    num_teeth: int,
    bore_mm: float,
    belt_height_mm: float,
    clearance_mm: float = 0.0,
    print_extra_mm: float = 0.0,
    hub_od_mm: float = 0.0,
    hub_height_mm: float = 0.0,
    spokes_enabled: bool = False,
    spoke_hub_od_mm: float = 0.0,
    rim_depth_mm: float = 0.0,
    sections: int = 48,
    flat_depth_mm: float = 0.0,
    keyway_w_mm: float = 0.0,
    keyway_h_mm: float = 0.0,
    spline=None,
) -> list:
    """Return [top_mesh, bottom_mesh] trimesh objects for the 3D preview.

    Uses fewer sections than the download STL (48 vs 64) to keep the preview
    lightweight.  Returns an empty list on any geometry error.

    When fp['top_separate'] is True and fp['flange_3dprint'] is True, the top
    flange is floated 10 mm above the hub top so the user can see the nubs.

    ``fp`` must be the dict produced by ``_parse_flange_params()`` in app.py.
    """
    if not fp:
        return []
    try:
        R_OD, _R_gb, tooth_ht = _pulley_radii(family, pitch, num_teeth, clearance_mm, print_extra_mm)
        # Adaptive sections: target ~3 mm chord on the outer radius; cap at caller's sections.
        sections = max(32, min(sections, round(2 * math.pi * R_OD / 3.0)))
        angle = max(8.0, min(25.0, fp['flange_angle_deg']))
        rim_r = max(0.5, fp['rim_radius_mm'])
        meshes = []

        if fp['flange_3dprint']:
            # Use rim boundary (R_OD - tooth_ht) as tooth reference when spokes enabled
            R_tr = R_OD - tooth_ht
            r_tooth_ref = R_tr if spokes_enabled else R_OD

            r_inner_bot = flange_inner_r_3dprint_bottom(bore_mm, spokes_enabled, spoke_hub_od_mm,
                                                        r_tooth_OD=r_tooth_ref, rim_depth_mm=rim_depth_mm)
            # Flange ID must be at the rim boundary (spoke outer edge)
            if spokes_enabled and rim_depth_mm > 0.0:
                r_inner = R_tr - rim_depth_mm
            else:
                r_inner = flange_inner_r_3dprint(bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                                                 r_tooth_OD=R_OD, rim_depth_mm=rim_depth_mm)
            f_h = max(0.1, fp['flange_height_mm'])
            prof     = profile_3dprint(r_inner,     R_OD, rim_r, angle, f_h)   # flare from the tips
            prof_bot = profile_3dprint(r_inner_bot, R_OD, rim_r, angle, f_h)

            top = _revolve_polygon(prof, sections)
            top = _open_for_ring(top, spline, 'top')

            # Add nubs to the bottom face of the top flange (in local coords, before translation)
            # Nubs only apply when: 3D print + top is separate + nubs_enabled
            if fp.get('top_separate', False) and fp.get('nubs_enabled'):
                nub_dia_mm = fp['nub_dia_mm']
                # Clamp nub height: min 1 mm, max 1/3 of belt height (per spec)
                nub_h      = max(1.0, min(fp['nub_height_mm'], belt_height_mm / 3.0))
                nub_allow  = fp['nub_allowance_mm']
                r_nub = _nub_circle_radius(R_OD, tooth_ht, nub_dia_mm)
                r_pin = max(0.1, (nub_dia_mm - nub_allow) / 2.0)
                # Physical nub is shorter than socket by the allowance height component
                nub_pin_h = max(0.1, nub_h - nub_allow)
                # Radial boundaries nubs must not breach:
                #   r_spoke_inner — hub boss boundary (inner spoke rim)
                #   r_spoke_outer — rim-to-spoke boundary (outer spoke rim)
                r_spoke_inner = (spoke_hub_od_mm / 2.0
                                 if (spokes_enabled and spoke_hub_od_mm > 0.0)
                                 else 0.0)
                # Use rim boundary (R_OD - tooth_ht - rim_depth), matching flange ID
                r_spoke_outer = ((R_OD - tooth_ht) - rim_depth_mm
                                 if (spokes_enabled and rim_depth_mm > 0.0)
                                 else 0.0)
                nub_cyls = []
                _NUB_EMBED = 0.5
                for x, y in _nub_xy(fp['nub_count'], r_nub):
                    cyl_h = nub_pin_h + _NUB_EMBED
                    cyl = trimesh.creation.cylinder(radius=r_pin, height=cyl_h, sections=16)
                    # Embed 0.5 mm into flange to avoid coplanar face at Z=0
                    cyl.apply_translation([x, y, (_NUB_EMBED - nub_pin_h) / 2.0])
                    nub_cyls.append(cyl)
                if nub_cyls:
                    try:
                        top = trimesh.boolean.union([top] + nub_cyls, engine='manifold')
                        clip_h = nub_pin_h + 2.0
                        # Clip nubs at flange ID — use spoke rim boundary if spokes active,
                        # else r_inner (the plain flange ID).  Always applied so nubs never
                        # protrude through the inner face of the flange ring.
                        clip_id = r_spoke_outer if r_spoke_outer > 0.0 else r_inner
                        if r_nub - r_pin < clip_id:
                            clip_cyl = trimesh.creation.cylinder(
                                radius=clip_id, height=clip_h, sections=64)
                            clip_cyl.apply_translation([0.0, 0.0, -nub_pin_h / 2.0])
                            top = trimesh.boolean.difference(
                                [top, clip_cyl], engine='manifold')
                        # Clip at spoke inner rim (hub boss surface) only if nubs extend into spoke hub
                        if r_spoke_inner > 0.0 and (r_nub - r_pin) < r_spoke_inner:
                            clip_cyl = trimesh.creation.cylinder(
                                radius=r_spoke_inner, height=clip_h, sections=64)
                            clip_cyl.apply_translation([0.0, 0.0, -nub_pin_h / 2.0])
                            top = trimesh.boolean.difference(
                                [top, clip_cyl], engine='manifold')
                    except Exception:
                        pass  # fall back to flange without nubs

            top = _subtract_bore_profile(top, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
            if fp.get('top_separate', False):
                # Float 10 mm above the hub top to reveal the nub face
                top_z = belt_height_mm + hub_height_mm + 10.0
            else:
                top_z = belt_height_mm
            top.apply_translation([0.0, 0.0, top_z])
            meshes.append(top)

            bot = _revolve_through_bore([(r, -z) for r, z in prof_bot], sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
            meshes.append(_open_for_ring(bot, spline, 'bottom'))
        else:
            plate_t = max(0.3, fp['plate_height_mm'])
            bend_r  = fp['bend_radius_mm'] if fp['bend_radius_mm'] > 0.0 else 1.5 * plate_t
            bend_r  = min(bend_r, rim_r * 0.8)

            r_inner_top = flange_inner_r_metal_top(bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                                                   r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)
            prof_top = profile_metal(r_inner_top, R_OD, rim_r, angle, plate_t, bend_r)
            top = _revolve_through_bore(prof_top, sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
            top = _open_for_ring(top, spline, 'top', printed=False)
            top.apply_translation([0.0, 0.0, belt_height_mm])
            meshes.append(top)

            r_inner_bot = flange_inner_r_metal_bottom(bore_mm, spokes_enabled, spoke_hub_od_mm,
                                                      r_tooth_OD=_R_gb, rim_depth_mm=rim_depth_mm)
            prof_bot = profile_metal(r_inner_bot, R_OD, rim_r, angle, plate_t, bend_r)
            prof_bot = [(r, -z) for r, z in prof_bot]  # flip: bend faces down, contact face at Z=0
            bot = _revolve_through_bore(prof_bot, sections, bore_mm, flat_depth_mm, keyway_w_mm, keyway_h_mm, spline, print_mm=print_extra_mm)
            meshes.append(_open_for_ring(bot, spline, 'bottom', printed=False))

        return meshes
    except Exception:
        return []

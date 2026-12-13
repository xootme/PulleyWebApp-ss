"""
step_worker_ss.py
Subprocess worker that generates STEP using the small_step Rust binary.

Usage:
    python step_worker_ss.py -  < params.json     (or the JSON as the one argument)

Accepts the same JSON parameter format as step_worker.py.
export_type controls the operation:

  'pulley' (default):
    small_step combined <input.dxf> <height_mm> [spoke_height_mm]
               [--top-3d|--top-metal ...]  [--nubs ...]
               [--bot-3d|--bot-metal ...]
               [--hub <od> <h> [--flat <d>] [--keyway <w> <h>]]

  'flange':
    small_step flange-3d  <r_inner> <r_od> <rim_r> <angle_deg> <height_mm> [top|bottom]
    small_step flange-metal <r_inner> <r_od> <rim_r> <angle_deg> <thick> <bend> [top|bottom]

  'belt':
    Generates belt DXF via generate_belt_dxf_for_step, then:
    small_step <belt.dxf> <height_mm>
    Required params: family, pitch, num_teeth_left, num_teeth_right,
                     center_dist_mm, belt_height_mm

  'all':
    Generates each part (P1, P2, belt) via small_step, merges into one STEP file.
    Required params: same as 'pulley' for P1, plus optional kw2 (P2 dict),
                     belt_kw (belt dict).
    Parts are merged with entity renumbering; no positional offset applied
    (all parts at origin — experimental).

  'assembly':
    The whole design as one assembly STEP: each part the STEP made alone at the
    origin, then small_step assemble names and places them (exporters/assembly.py).
    Required params: manifest, kw ({"1": kw1, "2": kw2}), belt_kw (with a belt).

Writes STEP bytes to stdout; errors to stderr.

Requires env var SMALL_STEP_BIN pointing to the small_step binary.
Features not yet supported by small_step (screw holes, captured nut) are
silently skipped — geometry still valid, just without those features.
"""
import sys
import json
import os
import subprocess
import tempfile
import re

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Minimum compatible small_step binary version (MAJOR, MINOR, PATCH).
# Bump MINOR when a new subcommand or flag is required; MAJOR on breaking CLI changes.
# A PATCH too when the app relies on what it fixes: 0.9.1 refuses by name the lobed
# captured-nut hubs it can't make, which the app stopped refusing itself (2026-10-07);
# 0.8.0 brought assemble, extrude, --color, --screw-z and --hub-skirt.
# 0.11.0: assemble keeps a separate top flange (and metal plates) placed with
# its pulley, and a round lobe's support cone reaching the spoke band is built
# (0.10.0 left it out of the STEP, valid and light).
# 0.11.1: two set screws whose holes meet (a round bore, r > 0.707 R) were
# self-intersecting, and a second screw reaching a D-flat or key slot's side
# INVALID; both built now, a hex pair past the meeting refused by name
# (0.11.2: a screw the key's own width builds again, as 0.11.0 built it).
# 0.18.2: a top flange printed in place whose hole lies inside a hub within the
# teeth takes the hub's radius as its hole; it ran up through the flange's band
# as a second solid (+3.77 %, the night of 2026-11-01).
# 0.18.4: a printed top flange is cut round a lobed captured-nut hub (0.18.3), and one
# whose lobe reaches the tooth tips is refused by name (nut_lobe_past_flange_flat; the page
# warns first, app._nut_lobe_past_flange); the Linux and Windows builds print the same
# maths (ss-core's dmath).
# 0.25.0: a lobed captured-nut hub's lobe is clipped to the rim, so a spoked one no longer
# overlaps it (0.22.1; 32 of SmallStep's 1152 spoked captured-nut builds lighter by exactly
# that overlap; the owner's "push" in SmallStep's tab); 0.22.2's edge cache; 0.23-0.25 change
# no pulley build. bin/small_step_linux is 0.25.0 (792c22d, static), pinned by its sha256 in
# exporters/small_step_pin.LINUX: raise this only with that binary and that pin.
SMALL_STEP_MIN_VERSION = (0, 25, 0)

_version_checked: dict = {}   # bin_path → True once verified
# small_step builds a captured nut under a top ring counterbore correctly from
# this version (and refuses the rest by name); before it, every such solid was invalid.
NUT_COUNTERBORE_VERSION = (0, 7, 0)
_versions: dict = {}          # bin_path → (major, minor, patch)


def _binary_version(ss_bin: str) -> tuple:
    """The binary's version, e.g. (0, 7, 0); (0, 0, 0) if it won't say."""
    if ss_bin not in _versions:
        try:
            out = subprocess.run([ss_bin, '--version'], capture_output=True, text=True, timeout=5).stdout
            _versions[ss_bin] = tuple(int(x) for x in out.split()[1].split('.'))
        except (OSError, IndexError, ValueError, subprocess.SubprocessError):
            _versions[ss_bin] = (0, 0, 0)
    return _versions[ss_bin]


_help: dict = {}              # bin_path → its --help text


def _has_flag(ss_bin: str, flag: str) -> bool:
    """Does this binary take `flag`? Asked of its --help: flags arrive between
    version bumps (--hub-skirt came after 0.7.0 under the same version), and a
    flag it doesn't know would fail the whole STEP."""
    if ss_bin not in _help:
        try:
            r = subprocess.run([ss_bin, '--help'], capture_output=True, text=True, timeout=10)
            _help[ss_bin] = r.stdout + r.stderr
        except (OSError, subprocess.SubprocessError):
            _help[ss_bin] = ''
    return f'[{flag} ' in _help[ss_bin] or f'[{flag}]' in _help[ss_bin]


def _check_binary_version(ss_bin: str) -> None:
    """Raise RuntimeError if the binary is older than SMALL_STEP_MIN_VERSION."""
    if ss_bin in _version_checked:
        return
    try:
        r = subprocess.run([ss_bin, '--version'], capture_output=True, text=True, timeout=5)
        # expects stdout: "small_step X.Y.Z"
        parts = r.stdout.strip().split()
        if len(parts) != 2 or parts[0] != 'small_step':
            raise RuntimeError(f'unexpected --version output: {r.stdout.strip()!r}')
        ver = tuple(int(x) for x in parts[1].split('.'))
        if ver < SMALL_STEP_MIN_VERSION:
            raise RuntimeError(
                f'small_step binary is v{parts[1]}, need >={".".join(str(x) for x in SMALL_STEP_MIN_VERSION)}. '
                f'Rebuild from source and update bin/small_step_linux.'
            )
    except FileNotFoundError:
        raise RuntimeError(f'small_step binary not executable: {ss_bin!r}')
    _version_checked[ss_bin] = True


def _profile_key(family: str, pitch: str) -> str:
    from geometry.pulley_geometry import PROFILE_KEY_PREFIX
    return PROFILE_KEY_PREFIX.get(family, '') + pitch


def _compute_rod(family, pitch, num_teeth, print_extra_mm, clearance_mm):
    """Return (R_OD, tooth_ht) for the given pulley spec."""
    from geometry.pulley_geometry import PULLEY_SPECS, getOuterDiameter
    key  = _profile_key(family, pitch)
    spec = PULLEY_SPECS[key]
    pld  = spec.get('pitch_line_diff', spec.get('pitchLineDiff', 0.0))
    r_od = getOuterDiameter(num_teeth, spec['pitch'], pld + print_extra_mm - clearance_mm) / 2.0
    return r_od, spec['tooth_ht']


def _nut_screw_z(params, hub_skirt):
    """Where the app centres a captured nut's screw: on the nut, hub_top − af/√3
    (step_exporter and the STL; small_step's own guess was 0.8 to 1.0 mm high).
    hub_top as the app builds it: the hub grown to hold the nut's pocket and
    to a radius for its wall, raised onto a flange it overhangs, plus its skirt."""
    import math
    from exporters.step_exporter import _nut_dims
    nut = params.get('screw_nut')
    waf, t_nut = tuple(nut) if nut else _nut_dims(float(params.get('screw_dia_mm', 0.0)))
    hub_h = max(float(params.get('hub_height_mm', 0.0)), 2.0 * (waf + 0.5) / math.sqrt(3))
    eff_r = max(float(params.get('hub_od_mm', 0.0)) / 2.0, float(params['bore_mm']) / 2.0 + 3.0 * t_nut)
    z_start = float(params['belt_height_mm'])
    if bool(params.get('flange_enabled', False)):
        r_od, _ = _compute_rod(params['family'], params['pitch'], int(params['num_teeth']),
                               float(params.get('print_extra_mm', 0.0)), float(params.get('clearance_mm', 0.0)))
        if eff_r > r_od:
            z_start += (float(params.get('flange_height_mm', 1.5)) if bool(params.get('flange_3dprint', True))
                        else float(params.get('plate_height_mm', 1.0)))
    return z_start + hub_skirt + hub_h - waf / math.sqrt(3)


def _nub_circle_r(r_tooth_od, tooth_ht, nub_dia_mm):
    # Rust NubParams.r_outer_mm = outer edge of nub circle; it subtracts dia/2 for centre.
    r_groove_bottom = r_tooth_od - tooth_ht
    margin = min(tooth_ht, 3.0)
    return r_groove_bottom - margin


def top_3d_flange_hole_r(bore_mm, hub_od_mm, spokes_on, spoke_hub_od_mm, rim_depth_mm, R_OD, tooth_ht):
    """The printed top flange's hole radius, as --top-3d is sent it (and the
    page's nubs check, app._nubs_in_flange_hole, asks it)."""
    from geometry.flange_geometry import flange_inner_r_3dprint
    # prof_r_tooth = the groove bottom with spokes, the OD without: only for
    # the inner edge (flange_inner_r: groove bottom - rim depth). The flange
    # itself flares from the tooth tips (R_OD) on every pulley.
    prof_r_tooth = R_OD - tooth_ht if spokes_on else R_OD
    r_inner = flange_inner_r_3dprint(
        bore_mm, hub_od_mm, spokes_on, spoke_hub_od_mm,
        r_tooth_OD=prof_r_tooth, rim_depth_mm=rim_depth_mm)
    if r_inner >= R_OD:
        # A hub wider than the pulley stands on the top flange: the flange
        # is a full disc from the bore under it, as the STL builds it. Its
        # hole at the hub's radius would reach past the tooth tips it flares
        # from: small_step 0.12 made that an inside-out solid, later ones
        # refuse it (the owner, 2026-10-12; GT2 30T with a 20 mm hub).
        r_inner = flange_inner_r_3dprint(
            bore_mm, 0.0, spokes_on, spoke_hub_od_mm,
            r_tooth_OD=prof_r_tooth, rim_depth_mm=rim_depth_mm)
    return r_inner


def _run_cmd(cmd) -> bytes:
    """Run cmd, return stdout bytes.  On failure write stderr and exit(1)."""
    result = subprocess.run(cmd, capture_output=True, check=False)
    if result.returncode != 0:
        sys.stderr.write(result.stderr.decode(errors='replace'))
        sys.exit(1)
    return result.stdout


def _translate_step_x(step_bytes: bytes, dx: float) -> bytes:
    """Translate a STEP B-rep solid by dx along X.

    Only CARTESIAN_POINT coordinates are positions; DIRECTION/VECTOR entities are
    orientation vectors and must NOT be shifted. Adding dx to the X of every
    CARTESIAN_POINT cleanly translates the solid in place.
    """
    if not dx or not step_bytes:
        return step_bytes
    text = step_bytes.decode('utf-8', errors='replace')

    # Match STEP number formats: 1.5  0.  1.  .5  1  1.5E3
    # The bare-trailing-dot form (0. 1.) is common in small_step output and
    # must be matched or axis-center points at integer X coords are skipped.
    _num = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
    pat = re.compile(
        r"(CARTESIAN_POINT\(\s*(?:'[^']*'|\$)\s*,\s*\(\s*)"
        rf"({_num})(\s*,\s*)({_num})(\s*,\s*)({_num})(\s*\)\s*\))"
    )

    def _shift(mo):
        x = float(mo.group(2)) + dx
        # STEP-friendly number: trim trailing zeros but keep a trailing dot.
        xs = repr(x)
        return f"{mo.group(1)}{xs}{mo.group(3)}{mo.group(4)}{mo.group(5)}{mo.group(6)}{mo.group(7)}"

    text = pat.sub(_shift, text)
    return text.encode('utf-8')


def _rotate_step_z(step_bytes: bytes, phi: float) -> bytes:
    """Rotate a STEP B-rep solid around the Z-axis by phi radians (compass CW).

    CW convention (matches _rot2d / SVG phase): x' = x·cos+y·sin, y' = -x·sin+y·cos.
    Both CARTESIAN_POINT (positions) and DIRECTION (surface normals / axis orientations)
    must be rotated — directions are orientation vectors and transform the same way as
    positions under a pure rotation (unlike translation, which leaves directions unchanged).
    """
    import math
    if abs(phi) < 1e-9 or not step_bytes:
        return step_bytes
    cos_phi = math.cos(phi)
    sin_phi = math.sin(phi)
    text = step_bytes.decode('utf-8', errors='replace')

    _num = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'

    def _make_rot_fn(cos_p, sin_p, z_pass_through=True):
        def _rot(mo):
            x, y = float(mo.group(2)), float(mo.group(4))
            xr = x * cos_p + y * sin_p
            yr = -x * sin_p + y * cos_p
            z_part = mo.group(6)  # preserve Z text exactly (no change for Z-rotation)
            return f"{mo.group(1)}{repr(xr)}{mo.group(3)}{repr(yr)}{mo.group(5)}{z_part}{mo.group(7)}"
        return _rot

    rot_fn = _make_rot_fn(cos_phi, sin_phi)

    for entity in ('CARTESIAN_POINT', 'DIRECTION'):
        pat = re.compile(
            rf"({entity}\(\s*(?:'[^']*'|\$)\s*,\s*\(\s*)"
            rf"({_num})(\s*,\s*)({_num})(\s*,\s*)({_num})(\s*\)\s*\))"
        )
        text = pat.sub(rot_fn, text)

    return text.encode('utf-8')


_STEP_PART_NAMES = {
    'pulley':        'Pulley',
    'top_flange':    'Top Flange',
    'bottom_flange': 'Bottom Flange',
    'hub':           'Hub',
    'belt':          'Belt',
    'flange':        'Flange',
}


def _rename_step_products(step_bytes: bytes, suffix: str = '', prefix: str = '') -> bytes:
    """Rename PRODUCT name fields in a STEP DATA section.

    Builds display names like "HTD-5M-40T Pulley 1" from snake_case STEP names.
    prefix  — pulley spec e.g. 'HTD-5M-40T' or belt spec e.g. 'HTD-5M-63T'
    suffix  — index suffix e.g. ' 1' or ' 2' (empty for single-pulley exports)
    """
    text = step_bytes.decode('utf-8', errors='replace')

    def _replace(m):
        old  = m.group(2)
        base = _STEP_PART_NAMES.get(old, old)
        if prefix:
            new = f'{prefix} {base}{suffix}'
        else:
            new = f'{base}{suffix}'
        return f"{m.group(1)}'{new}','{new}'"

    # Match only bare PRODUCT( lines (not PRODUCT_DEFINITION, PRODUCT_CONTEXT, etc.)
    text = re.sub(
        r'(^#\d+=PRODUCT\()\'([^\']+)\',\'[^\']*\'',
        _replace,
        text,
        flags=re.MULTILINE,
    )
    return text.encode('utf-8')


def _merge_steps(step_parts: list, label: str = 'assembly') -> bytes:
    """Concatenate multiple STEP DATA sections, renumbering entity IDs.

    Each part's entities are offset so IDs don't collide.  No positional
    transforms are applied — all parts share the same coordinate origin.
    """
    all_data = []
    offset = 0

    for part_bytes in step_parts:
        if not part_bytes:
            continue
        text = part_bytes.decode('utf-8', errors='replace')
        m = re.search(r'\bDATA;\s*(.*?)\s*ENDSEC;', text, re.DOTALL | re.IGNORECASE)
        if not m:
            continue
        data = m.group(1).strip()

        nums = [int(n) for n in re.findall(r'^#(\d+)\s*=', data, re.MULTILINE)]
        if not nums:
            continue
        max_num = max(nums)

        if offset > 0:
            data = re.sub(r'#(\d+)', lambda mo: f'#{int(mo.group(1)) + offset}', data)

        all_data.append(data)
        offset += max_num

    header = (
        'ISO-10303-21;\n'
        'HEADER;\n'
        f"FILE_DESCRIPTION(('{label}'),'2;1');\n"
        f"FILE_NAME('{label}.step','',(''),(''),'',$,$);\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\n"
        'ENDSEC;\n'
        'DATA;\n'
    )
    return (header + '\n'.join(all_data) + '\nENDSEC;\nEND-ISO-10303-21;\n').encode('utf-8')


class Refused(ValueError):
    """A design STEP can't be made of, with the reason the user sees: main()
    prints only the message, which the app returns as the download's error."""


def _build_pulley_cmd(params, ss_bin, dxf_tmp):
    """Build the small_step combined command for a pulley."""
    family          = params['family']
    pitch           = params['pitch']
    num_teeth       = int(params['num_teeth'])
    bore_mm         = float(params['bore_mm'])
    belt_height_mm  = float(params['belt_height_mm'])
    clearance_mm    = float(params.get('clearance_mm', 0.0))
    backlash_mm     = float(params.get('backlash_mm', 0.0))
    print_extra_mm  = float(params.get('print_extra_mm', 0.0))
    spoke_count     = int(params.get('spoke_count', 0))
    spoke_width_mm  = float(params.get('spoke_width_mm', 0.0))
    spoke_hub_od_mm = float(params.get('spoke_hub_od_mm', 0.0))
    rim_depth_mm    = float(params.get('rim_depth_mm', 0.0))
    fillet_tip_mm   = float(params.get('fillet_tip_mm', 0.0))
    fillet_base_mm  = float(params.get('fillet_base_mm', 0.0))
    spoke_height_mm = float(params.get('spoke_height_mm', 0.0))
    spline          = params.get('spline')
    hub_od_mm       = float(params.get('hub_od_mm', 0.0))
    hub_height_mm   = float(params.get('hub_height_mm', 0.0))
    flat_depth_mm   = float(params.get('flat_depth_mm', 0.0))
    keyway_w_mm     = float(params.get('keyway_w_mm', 0.0))
    keyway_h_mm     = float(params.get('keyway_h_mm', 0.0))
    flange_enabled      = bool(params.get('flange_enabled', False))
    flange_3dprint      = bool(params.get('flange_3dprint', True))
    flange_angle_deg    = float(params.get('flange_angle_deg', 15.0))
    flange_rim_r_mm     = float(params.get('flange_rim_radius_mm', 3.0))
    flange_height_mm    = float(params.get('flange_height_mm', 1.5))
    plate_height_mm     = float(params.get('plate_height_mm', 1.0))
    bend_radius_mm      = float(params.get('bend_radius_mm', 0.0))
    nubs_enabled        = bool(params.get('nubs_enabled', False))
    nub_count           = int(params.get('nub_count', 4))
    nub_dia_mm          = float(params.get('nub_dia_mm', 3.0))
    nub_height_mm       = float(params.get('nub_height_mm', 2.0))
    nub_allowance_mm    = float(params.get('nub_allowance_mm', 0.2))

    cmd = [ss_bin, 'combined', dxf_tmp, str(belt_height_mm)]

    if spoke_height_mm > 0.0:
        cmd.append(str(spoke_height_mm))

    if flange_enabled:
        from geometry.flange_geometry import (
            flange_inner_r_3dprint, flange_inner_r_3dprint_bottom,
            flange_inner_r_metal_top, flange_inner_r_metal_bottom,
        )
        R_OD, tooth_ht = _compute_rod(family, pitch, num_teeth, print_extra_mm, clearance_mm)
        _R_tr = R_OD - tooth_ht
        spokes_on = spoke_count > 0

        if flange_3dprint:
            prof_r_tooth = _R_tr if spokes_on else R_OD
            r_inner_top = top_3d_flange_hole_r(bore_mm, hub_od_mm, spokes_on, spoke_hub_od_mm,
                                               rim_depth_mm, R_OD, tooth_ht)
            r_inner_bot = flange_inner_r_3dprint_bottom(
                bore_mm, spokes_on, spoke_hub_od_mm,
                r_tooth_OD=prof_r_tooth, rim_depth_mm=rim_depth_mm)
            cmd += ['--top-3d',
                    str(r_inner_top), str(R_OD),
                    str(flange_rim_r_mm), str(flange_angle_deg), str(flange_height_mm)]
            if nubs_enabled:
                import math as _math
                r_nub = _nub_circle_r(R_OD, tooth_ht, nub_dia_mm)
                r_nub_centre = r_nub - nub_dia_mm / 2.0
                if r_nub_centre > 0:
                    max_safe = max(1, int(_math.pi * r_nub_centre / (nub_dia_mm / 2.0)))
                    if nub_count > max_safe:
                        sys.stderr.write(
                            f'warning: nub_count {nub_count} clamped to {max_safe}'
                            f' (nubs overlap at r={r_nub_centre:.1f} mm)\n'
                        )
                        nub_count = max_safe
                cmd += ['--nubs',
                        str(nub_count), str(nub_dia_mm),
                        str(nub_height_mm), str(nub_allowance_mm), str(r_nub)]
            cmd += ['--bot-3d',
                    str(r_inner_bot), str(R_OD),
                    str(flange_rim_r_mm), str(flange_angle_deg), str(flange_height_mm)]
        else:
            _bend = bend_radius_mm if bend_radius_mm > 0.0 else 1.5 * plate_height_mm
            _bend = min(_bend, flange_rim_r_mm * 0.8)
            r_inner_top = flange_inner_r_metal_top(
                bore_mm, hub_od_mm, spokes_on, spoke_hub_od_mm,
                r_tooth_OD=_R_tr, rim_depth_mm=rim_depth_mm)
            r_inner_bot = flange_inner_r_metal_bottom(
                bore_mm, spokes_on, spoke_hub_od_mm,
                r_tooth_OD=_R_tr, rim_depth_mm=rim_depth_mm)
            cmd += ['--top-metal',
                    str(r_inner_top), str(R_OD),
                    str(flange_rim_r_mm), str(flange_angle_deg),
                    str(plate_height_mm), str(_bend)]
            cmd += ['--bot-metal',
                    str(r_inner_bot), str(R_OD),
                    str(flange_rim_r_mm), str(flange_angle_deg),
                    str(plate_height_mm), str(_bend)]

        # A separate top flange is its own piece, so it must be its own
        # PRODUCT in the STEP rather than folded into the pulley's. Without
        # this, small_step folds every PRINTED flange in (a metal plate
        # already got its own), so a flange the user is going to print
        # separately could not be separated in CAD from the pulley it is not
        # attached to.
        if bool(params.get('flange_top_separate', False)):
            cmd += ['--flange-separate', 'top']

    sent_hole = None              # the screw hole small_step is told to cut (None: its nominal one)
    hub_skirt = 0.0
    nut_screw = False             # a captured nut's screw: its height is the app's (--screw-z)
    if hub_od_mm > bore_mm and hub_height_mm > 0.0:
        cmd += ['--hub', str(hub_od_mm), str(hub_height_mm)]
        # A flanged hub without spokes fills the flange's thickness and then stands
        # its full height proud of it (step_exporter's _flange_ext_step; the STL
        # does the same): a printed flange's height, a metal one's plate. The rule
        # is the app's, so it is sent, not left for small_step to guess.
        # Sent last (below): placed inside the hub's group it ended the group early,
        # "rim_r must be a number, got --screw-hole".
        has_spokes = spoke_count > 0 and spoke_width_mm > 0.0
        hub_skirt = ((flange_height_mm if flange_3dprint else plate_height_mm)
                     if flange_enabled and not has_spokes else 0.0)
        if flat_depth_mm > 0.0:
            cmd += ['--flat', str(flat_depth_mm)]
        if keyway_w_mm > 0.0 and keyway_h_mm > 0.0:
            cmd += ['--keyway', str(keyway_w_mm), str(keyway_h_mm)]
        screw_dia_mm = float(params.get('screw_dia_mm', 0.0))
        screw_count  = int(params.get('screw_count', 0))
        captured_nut = bool(params.get('captured_nut', False))
        if screw_dia_mm > 0.0 and screw_count > 0:
            # One screw on a D-flat or keyway, on the flat / key, as the STL cuts it
            # (step_exporter: screw_angles = [0.0]); a second, 90° round, had no
            # part in the model and its nut pocket can leave the hub invalid.
            if flat_depth_mm > 0.0 or (keyway_w_mm > 0.0 and keyway_h_mm > 0.0):
                screw_count = 1
            cmd += ['--screws', str(screw_dia_mm), str(screw_count)]
            # The hole the STL and the cadquery STEP cut (ADR-013): threaded round
            # or hex, a nut's clearance hole, an insert's — not the nominal one.
            hole = params.get('screw_hole') or {}
            if _has_flag(ss_bin, '--screw-hole'):
                if hole.get('shape') == 'hex' and hole.get('flats'):
                    cmd += ['--screw-hole', 'hex', str(float(hole['flats']))]
                    sent_hole = hole
                elif hole.get('diameter'):
                    cmd += ['--screw-hole', 'round', str(float(hole['diameter']))]
                    sent_hole = hole
            if captured_nut:
                cmd += ['--captured-nut']
                # The named size's own nut (an inch screw's is not the nearest metric one)
                nut = params.get('screw_nut')
                if nut and _has_flag(ss_bin, '--nut'):
                    cmd += ['--nut', str(float(nut[0])), str(float(nut[1]))]
                nut_screw = True
            elif (spline or {}).get('kind') == 'hex':
                # A hex bar's six flats sit at multiples of 60 degrees from
                # +X, so the 90 default lands on a CORNER and the screw would
                # meet an edge instead of a face (report section 4).
                cmd += ['--screw-step', '120']
    else:
        # No hub: the bore's flat or key still goes through the belt section, as the STL
        # cuts it. Sent only with a hub before, so a hubless keyed pulley's STEP had a
        # round bore (nightly random design, 2026-10-23: 1.5 % heavier than its STL).
        if flat_depth_mm > 0.0:
            cmd += ['--flat', str(flat_depth_mm)]
        if keyway_w_mm > 0.0 and keyway_h_mm > 0.0:
            cmd += ['--keyway', str(keyway_w_mm), str(keyway_h_mm)]

    # A captured nut and a top ring counterbore share the hub's top face: refuse
    # what can't be built, by name (geometry/nut_counterbore.py; the small_step
    # session's handoff, 2026-10-06: every such design gave an invalid STEP).
    from geometry.nut_counterbore import problems as _nut_cb_problems
    why = _nut_cb_problems(
        bore_mm=bore_mm, hub_od_mm=hub_od_mm, hub_height_mm=hub_height_mm,
        screw_count=int(params.get('screw_count', 0)), captured_nut=bool(params.get('captured_nut', False)),
        screw_dia_mm=float(params.get('screw_dia_mm', 0.0)), spline=spline,
        flat_depth_mm=flat_depth_mm, keyway_h_mm=keyway_h_mm,
        nut=params.get('screw_nut'), hole=sent_hole)
    if why:
        raise Refused(' '.join(w[0].upper() + w[1:] for w in why))
    # A captured nut in a hub too narrow for it: a key slot pushing the pocket out
    # through the wall round its screw (invalid; small_step refuses it by name)
    # (geometry/captured_nut_hub.py).
    from geometry.captured_nut_hub import problems as _nut_hub_problems
    why = _nut_hub_problems(
        bore_mm=bore_mm, hub_od_mm=hub_od_mm, hub_height_mm=hub_height_mm,
        screw_count=int(params.get('screw_count', 0)), captured_nut=bool(params.get('captured_nut', False)),
        screw_dia_mm=float(params.get('screw_dia_mm', 0.0)), flat_depth_mm=flat_depth_mm,
        keyway_w_mm=keyway_w_mm, keyway_h_mm=keyway_h_mm, spline=spline, nut=params.get('screw_nut'),
        hole=sent_hole)
    if why:
        raise Refused(' '.join(w[0].upper() + w[1:] for w in why))
    rt_ = (spline or {}).get('retainer') or {}
    if (_binary_version(ss_bin) < NUT_COUNTERBORE_VERSION and bool(params.get('captured_nut', False))
            and int(params.get('screw_count', 0)) > 0 and hub_od_mm > bore_mm and hub_height_mm > 0
            and 'top' in (rt_.get('cb_faces', rt_.get('faces')) or [])):
        # Before 0.7.0 small_step made an INVALID solid of any captured nut under a
        # top counterbore, conforming or not (measured, the handoff of 2026-10-06).
        raise Refused("A captured nut and the retaining ring's top counterbore can't be made in STEP "
                      "together yet — untick Make counterbore on the top face, or hold the screw by its "
                      "thread or an insert instead of a nut.")

    # Retaining-ring counterbores, one per ringed face (report section 3).
    retainer = (spline or {}).get('retainer') or {}
    # `cb_faces`, not `faces`: a ring's counterbore is optional per face as of
    # 2.0.1, and `faces` is every ringed face. Looping `faces` would cut a
    # recess the user turned off -- and the STL keeps that material, so the
    # STEP would quietly disagree with it rather than fail. The fallback keeps
    # designs and links from before the choice, which carry no `cb_faces`.
    for face in retainer.get('cb_faces', retainer.get('faces')) or []:
        cb_d = float(retainer.get('cb_d') or 0.0)
        cb_depth = float(retainer.get('cb_depth') or 0.0)
        if cb_d > 0.0 and cb_depth > 0.0:
            cmd += ['--counterbore', str(face), str(cb_d), str(cb_depth)]

    skirt_sent = hub_skirt > 0.0 and _has_flag(ss_bin, '--hub-skirt')
    if skirt_sent:
        cmd += ['--hub-skirt', str(hub_skirt)]
    if nut_screw and _has_flag(ss_bin, '--screw-z'):
        cmd += ['--screw-z', str(_nut_screw_z(params, hub_skirt if skirt_sent else 0.0))]
    # The part's colour (exporters/colors.py), every body of it; absent for a pulley
    # made for an assembly, whose manifest paints it (small_step refuses both).
    if params.get('color') and _has_flag(ss_bin, '--color'):
        cmd += ['--color', str(params['color'])]

    return cmd


def _generate_pulley_bytes(params, ss_bin) -> bytes:
    """Generate STEP for one pulley via small_step combined; return bytes."""
    family         = params['family']
    pitch          = params['pitch']
    num_teeth      = int(params['num_teeth'])
    bore_mm        = float(params['bore_mm'])
    clearance_mm   = float(params.get('clearance_mm', 0.0))
    backlash_mm    = float(params.get('backlash_mm', 0.0))
    print_extra_mm = float(params.get('print_extra_mm', 0.0))
    spoke_count    = int(params.get('spoke_count', 0))
    spoke_width_mm = float(params.get('spoke_width_mm', 0.0))
    spoke_hub_od_mm= float(params.get('spoke_hub_od_mm', 0.0))
    rim_depth_mm   = float(params.get('rim_depth_mm', 0.0))
    fillet_tip_mm  = float(params.get('fillet_tip_mm', 0.0))
    fillet_base_mm = float(params.get('fillet_base_mm', 0.0))

    from exporters.dxf_exporter import generate_dxf
    dxf_bytes = generate_dxf(
        family=family, pitch=pitch, num_teeth=num_teeth,
        bore_mm=bore_mm, clearance_mm=clearance_mm, backlash_mm=backlash_mm,
        print_extra_mm=print_extra_mm,
        spoke_count=spoke_count,
        spoke_width_mm=spoke_width_mm, spoke_hub_od_mm=spoke_hub_od_mm,
        rim_depth_mm=rim_depth_mm, fillet_tip_mm=fillet_tip_mm, fillet_base_mm=fillet_base_mm,
        flat_depth_mm=0.0, keyway_w_mm=0.0, keyway_h_mm=0.0,
        # The bore's own outline when it is a spline or a hex bar: written to
        # the BORE layer as LINE / ARC entities in place of the circle, which
        # is what small_step 0.5.0 reads (report section 1).
        spline=params.get('spline'),
    )
    if isinstance(dxf_bytes, str):
        dxf_bytes = dxf_bytes.encode()

    with tempfile.NamedTemporaryFile(suffix='.dxf', delete=False, mode='wb') as f:
        dxf_tmp = f.name
        f.write(dxf_bytes)

    try:
        cmd = _build_pulley_cmd(params, ss_bin, dxf_tmp)
        return _run_cmd(cmd)
    finally:
        try:
            os.unlink(dxf_tmp)
        except OSError:
            pass



def _generate_belt_bytes(belt_params, ss_bin) -> bytes:
    """Generate belt STEP via belt DXF + small_step basic command; return bytes."""
    from exporters.dxf_exporter import generate_belt_dxf_for_step
    family          = belt_params['family']
    pitch           = belt_params['pitch']
    num_teeth_left  = int(belt_params['num_teeth_left'])
    num_teeth_right = int(belt_params['num_teeth_right'])
    center_dist_mm  = float(belt_params['center_dist_mm'])
    belt_height_mm  = float(belt_params['belt_height_mm'])

    dxf_bytes = generate_belt_dxf_for_step(
        family=family, pitch=pitch,
        num_teeth1=num_teeth_left, num_teeth2=num_teeth_right,
        center_dist_mm=center_dist_mm,
    )
    if isinstance(dxf_bytes, str):
        dxf_bytes = dxf_bytes.encode()

    with tempfile.NamedTemporaryFile(suffix='.dxf', delete=False, mode='wb') as f:
        dxf_tmp = f.name
        f.write(dxf_bytes)

    try:
        return _run_cmd([ss_bin, 'belt', dxf_tmp, str(belt_height_mm)])
    finally:
        try:
            os.unlink(dxf_tmp)
        except OSError:
            pass


def _export_flange(params, ss_bin):
    """Handle export_type='flange': calls small_step flange-3d or flange-metal."""
    from geometry.flange_geometry import (
        flange_inner_r_3dprint, flange_inner_r_3dprint_bottom,
        flange_inner_r_metal_top, flange_inner_r_metal_bottom,
    )
    family          = params['family']
    pitch           = params['pitch']
    num_teeth       = int(params['num_teeth'])
    bore_mm         = float(params['bore_mm'])
    clearance_mm    = float(params.get('clearance_mm', 0.0))
    print_extra_mm  = float(params.get('print_extra_mm', 0.0))
    hub_od_mm       = float(params.get('hub_od_mm', 0.0))
    spokes_enabled  = bool(params.get('spokes_enabled', False))
    spoke_hub_od_mm = float(params.get('spoke_hub_od_mm', 0.0))
    rim_depth_mm    = float(params.get('rim_depth_mm', 0.0))
    flange_3dprint  = bool(params.get('flange_3dprint', True))
    flange_angle_deg= float(params.get('flange_angle_deg', 15.0))
    rim_radius_mm   = float(params.get('rim_radius_mm', 3.0))
    flange_height_mm= float(params.get('flange_height_mm', 1.5))
    plate_height_mm = float(params.get('plate_height_mm', 1.0))
    bend_radius_mm  = float(params.get('bend_radius_mm', 0.0))
    which           = params.get('which', 'top')

    R_OD, tooth_ht = _compute_rod(family, pitch, num_teeth, print_extra_mm, clearance_mm)
    side_str = 'bottom' if which == 'bottom' else 'top'
    _R_tr = R_OD - tooth_ht        # both kinds (the metal one's was unset: every metal flange STEP failed)

    if flange_3dprint:
        prof_r_tooth = _R_tr if spokes_enabled else R_OD
        if which == 'bottom':
            r_inner = flange_inner_r_3dprint_bottom(
                bore_mm, spokes_enabled, spoke_hub_od_mm,
                r_tooth_OD=prof_r_tooth, rim_depth_mm=rim_depth_mm)
        else:
            r_inner = flange_inner_r_3dprint(
                bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                r_tooth_OD=prof_r_tooth, rim_depth_mm=rim_depth_mm)
        cmd = [ss_bin, 'flange-3d',
               str(r_inner), str(R_OD), str(rim_radius_mm),          # flare from the tips
               str(flange_angle_deg), str(flange_height_mm), side_str]
    else:
        _bend = bend_radius_mm if bend_radius_mm > 0.0 else 1.5 * plate_height_mm
        _bend = min(_bend, rim_radius_mm * 0.8)
        if which == 'bottom':
            r_inner = flange_inner_r_metal_bottom(
                bore_mm, spokes_enabled, spoke_hub_od_mm,
                r_tooth_OD=_R_tr, rim_depth_mm=rim_depth_mm)
        else:
            r_inner = flange_inner_r_metal_top(
                bore_mm, hub_od_mm, spokes_enabled, spoke_hub_od_mm,
                r_tooth_OD=_R_tr, rim_depth_mm=rim_depth_mm)
        cmd = [ss_bin, 'flange-metal',
               str(r_inner), str(R_OD), str(rim_radius_mm),
               str(flange_angle_deg), str(plate_height_mm), str(_bend), side_str]

    sys.stdout.buffer.write(_run_cmd(cmd))


def _generate_assembly_bytes(params, ss_bin):
    """The whole design as one assembly STEP (exporters/assembly.py): params are
    {"manifest": assembly.manifest(...), "kw": {"1": kw1, "2": kw2}, "belt_kw": ...};
    each "make" part is the STEP this worker already makes, alone and unmoved —
    small_step assemble places it."""
    from exporters.assembly import assemble_step
    kws, belt_kw = params['kw'], params.get('belt_kw')

    def make(spec):
        # A part in an assembly is painted by the manifest, so it is made without a
        # colour of its own (small_step refuses both); a lone pulley brings its own.
        if spec['kind'] == 'pulley':
            kw = dict(kws[str(spec['pulley'])])
            kw.pop('color', None)
            if spec.get('color'):
                kw['color'] = spec['color']
            return _generate_pulley_bytes(kw, ss_bin)
        if spec['kind'] == 'belt' and belt_kw:
            return _generate_belt_bytes(dict(belt_kw), ss_bin)
        raise RuntimeError(f'no STEP for part {spec}')

    return assemble_step(params['manifest'], make, ss_bin)


def run(params: dict, ss_bin: str) -> bytes:
    """Generate STEP bytes in-process (used by the PyInstaller frozen build).

    Same logic as main() but accepts params directly and returns bytes instead
    of writing to stdout.  Raises RuntimeError on failure.
    """
    params = dict(params)   # don't mutate caller's dict
    export_type = params.pop('export_type', 'pulley')

    if export_type == 'flange':
        import io as _io2
        buf = _io2.BytesIO()
        old_buf = sys.stdout
        sys.stdout = type(sys.stdout)(buf)  # won't work cleanly — call helper
        # _export_flange writes to sys.stdout.buffer; capture via monkey-patch
        class _CaptureBuf:
            def __init__(self): self.data = b''
            def write(self, b): self.data += b
            def flush(self): pass
        cap = _CaptureBuf()
        class _FakeStdout:
            buffer = cap
        old_stdout = sys.stdout
        sys.stdout = _FakeStdout()
        try:
            _export_flange(params, ss_bin)
        finally:
            sys.stdout = old_stdout
        return cap.data

    if export_type == 'belt':
        return _generate_belt_bytes(params, ss_bin)

    if export_type == 'assembly':
        return _generate_assembly_bytes(params, ss_bin)

    if export_type == 'all':
        kw2      = params.pop('kw2', None)
        belt_kw  = params.pop('belt_kw', None)
        family   = params.get('family', 'HTD')
        pitch    = params.get('pitch', '5M')
        nt1      = int(params.get('num_teeth', 0))
        prefix1  = f'{family}-{pitch}-{nt1}T'

        phi_left = phi_right = 0.0
        if belt_kw:
            from geometry.pulley_geometry import build_two_pulley_belt, BELT_FAMILIES
            if family in BELT_FAMILIES:
                num_t1 = int(belt_kw.get('num_teeth_left',  params.get('num_teeth', 20)))
                num_t2 = int(belt_kw.get('num_teeth_right', kw2.get('num_teeth', num_t1) if kw2 else num_t1))
                cdist  = float(belt_kw.get('center_dist_mm', 0.0))
                try:
                    _, _, phi_left, phi_right = build_two_pulley_belt(
                        family, pitch, num_t1, num_t2, cdist, x_offset=0.0
                    )
                except Exception:
                    phi_left = phi_right = 0.0

        p1_bytes = _generate_pulley_bytes(params, ss_bin)
        p1_bytes = _rotate_step_z(p1_bytes, phi_left)
        suffix1  = ' 1' if kw2 else ''
        p1_bytes = _rename_step_products(p1_bytes, suffix1, prefix1)
        parts    = [p1_bytes]

        if kw2:
            fam2    = kw2.get('family', family)
            pit2    = kw2.get('pitch', pitch)
            nt2     = int(kw2.get('num_teeth', 0))
            prefix2 = f'{fam2}-{pit2}-{nt2}T'
            p2_bytes = _generate_pulley_bytes(kw2, ss_bin)
            p2_bytes = _rotate_step_z(p2_bytes, phi_right)
            cdist = float(belt_kw.get('center_dist_mm', 0.0)) if belt_kw else 0.0
            if cdist:
                p2_bytes = _translate_step_x(p2_bytes, cdist)
            p2_bytes = _rename_step_products(p2_bytes, ' 2', prefix2)
            parts.append(p2_bytes)

        if belt_kw:
            n_belt = int(belt_kw.get('n_belt_teeth', 0))
            belt_prefix = f'{family}-{pitch}-{n_belt}T' if n_belt else f'{family}-{pitch}'
            parts.append(_rename_step_products(_generate_belt_bytes(belt_kw, ss_bin), prefix=belt_prefix))

        label = f'{family}-{pitch}-assembly'
        return _merge_steps(parts, label)

    # Default: 'pulley'
    return _generate_pulley_bytes(params, ss_bin)


def main():
    # The design comes on stdin ('-'): an assembly's manifest is past Windows'
    # 32,767-character command line (WinError 206), and Linux's 128 KB per argument.
    arg = sys.argv[1] if len(sys.argv) > 1 else '-'
    params = json.loads(sys.stdin.read() if arg == '-' else arg)

    ss_bin = os.environ.get('SMALL_STEP_BIN', '')
    if not ss_bin or not os.path.isfile(ss_bin):
        _app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        _exe = 'small_step.exe' if os.name == 'nt' else 'small_step'
        _candidates = [
            # Pre-compiled Linux binary committed to the repo (Render path)
            os.path.join(_app_root, 'bin', 'small_step_linux'),
            # Local dev: built from source in the small_step submodule/sibling dir
            os.path.join(_app_root, 'small_step', 'target', 'release', _exe),
        ]
        for _c in _candidates:
            if os.path.isfile(_c):
                ss_bin = _c
                break
        if not ss_bin:
            sys.stderr.write(
                f'small_step binary not found. Set SMALL_STEP_BIN, or rebuild \n'
                f'bin/small_step_linux per small_step/RELEASE.md (static build).\n'
                f'Looked at: {_candidates}\n'
            )
            sys.exit(1)

    try:
        _check_binary_version(ss_bin)
    except RuntimeError as e:
        sys.stderr.write(f'small_step version error: {e}\n')
        sys.exit(1)

    export_type = params.pop('export_type', 'pulley')

    if export_type == 'flange':
        _export_flange(params, ss_bin)
        return

    if export_type == 'belt':
        sys.stdout.buffer.write(_generate_belt_bytes(params, ss_bin))
        return

    if export_type == 'assembly':
        sys.stdout.buffer.write(_generate_assembly_bytes(params, ss_bin))
        return

    if export_type == 'all':
        kw2      = params.pop('kw2', None)
        belt_kw  = params.pop('belt_kw', None)
        family   = params.get('family', 'HTD')
        pitch    = params.get('pitch', '5M')
        nt1      = int(params.get('num_teeth', 0))
        prefix1  = f'{family}-{pitch}-{nt1}T'

        # Compute tooth-phase offsets so pulley grooves mesh with belt teeth.
        # build_two_pulley_belt returns phi in compass-CW radians (same convention
        # as _rot2d / SVG / STL exporters). x_offset=0 matches the belt DXF origin
        # (left pulley centre at 0,0).
        phi_left = phi_right = 0.0
        if belt_kw:
            from geometry.pulley_geometry import build_two_pulley_belt, BELT_FAMILIES
            if family in BELT_FAMILIES:
                num_t1 = int(belt_kw.get('num_teeth_left',  params.get('num_teeth', 20)))
                num_t2 = int(belt_kw.get('num_teeth_right', kw2.get('num_teeth', num_t1) if kw2 else num_t1))
                cdist  = float(belt_kw.get('center_dist_mm', 0.0))
                try:
                    _, _, phi_left, phi_right = build_two_pulley_belt(
                        family, pitch, num_t1, num_t2, cdist, x_offset=0.0
                    )
                except Exception:
                    phi_left = phi_right = 0.0

        p1_bytes = _generate_pulley_bytes(params, ss_bin)
        p1_bytes = _rotate_step_z(p1_bytes, phi_left)
        suffix1  = ' 1' if kw2 else ''
        p1_bytes = _rename_step_products(p1_bytes, suffix1, prefix1)
        parts    = [p1_bytes]

        if kw2:
            fam2    = kw2.get('family', family)
            pit2    = kw2.get('pitch', pitch)
            nt2     = int(kw2.get('num_teeth', 0))
            prefix2 = f'{fam2}-{pit2}-{nt2}T'
            p2_bytes = _generate_pulley_bytes(kw2, ss_bin)
            p2_bytes = _rotate_step_z(p2_bytes, phi_right)
            cdist = float(belt_kw.get('center_dist_mm', 0.0)) if belt_kw else 0.0
            if cdist:
                p2_bytes = _translate_step_x(p2_bytes, cdist)
            p2_bytes = _rename_step_products(p2_bytes, ' 2', prefix2)
            parts.append(p2_bytes)

        if belt_kw:
            n_belt = int(belt_kw.get('n_belt_teeth', 0))
            belt_prefix = f'{family}-{pitch}-{n_belt}T' if n_belt else f'{family}-{pitch}'
            parts.append(_rename_step_products(_generate_belt_bytes(belt_kw, ss_bin), prefix=belt_prefix))

        label = f'{family}-{pitch}-assembly'
        sys.stdout.buffer.write(_merge_steps(parts, label))
        return

    # Default: 'pulley'
    sys.stdout.buffer.write(_generate_pulley_bytes(params, ss_bin))


def _main():
    try:
        main()
    except Refused as e:
        sys.stderr.write(f'{e}\n')
        sys.exit(2)


if __name__ == '__main__':
    _main()

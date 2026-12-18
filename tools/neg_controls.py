"""Negative controls: break one formula or check at a time; the tests meant to
catch it must fail; then restore. From the repo root, with the test interpreter
(the controls run `python -m pytest` with it, and the STEP tests need OCP):

  C:/Users/cmyer/Documents/PulleyWebApp/.venv312/Scripts/python.exe tools/neg_controls.py
      [name filter ...] [--all] [--whole-suite]

The controls are this file's BREAKS: name -> (file, the text, its broken form).
The runner is cct_common.testing.controls (0.25.2, from Bevel Gear Designer's
pilot; in a big function, only the tests that reached the broken line): by default only the controls whose check changed since each was last
caught; each on the *tests* that ran what it breaks (tests/suite.py records
them), cheapest first, with -x, the first that fails ending it, the whole suite
as the fallback (SCOPE or MISSED); CCT_TEST_CPUS lanes, each breaking its own
copy of the tree. A filter runs every control whose name holds it; --all runs
them all (tools/nightly_test.py does, every night).

A starter set (2026-10-21): the breaks that matter most, not yet every check."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import affected  # noqa: E402,F401  (configures cct_common.testing.affected with the pulley's rules)
import nightly_test  # noqa: E402
from cct_common.testing import controls  # noqa: E402

PG, SE, SF, SS = ("geometry/pulley_geometry.py", "exporters/step_exporter.py", "geometry/spoke_fit.py",
                  "geometry/set_screw.py")
AP, EP = "app.py", "edge_proxy.py"
BREAKS = {  # name: (file, old, new); old must occur exactly once
    # the pulley itself
    "pitch diameter": (PG, "return (numTeeth * pitch_mm) / math.pi", "return (numTeeth * pitch_mm) / (2 * math.pi)"),
    "outside diameter: the pitch line offset": (PG, "return getPitchDiameter(numTeeth, pitch_mm) - 2.0 * offset_mm",
                                                "return getPitchDiameter(numTeeth, pitch_mm) - offset_mm"),
    "teeth from the outside diameter": (PG, "return round((outerDia_mm + 2.0 * offset_mm) * math.pi / pitch_mm)",
                                        "return round(outerDia_mm * math.pi / pitch_mm)"),
    "RPP pitch diameter": (PG, "    PD    = number_of_teeth * pitch / math.pi", "    PD    = number_of_teeth * pitch / 3.0"),
    # hub screws (ADR-013, ADR-018; the hex hole corner-up, owner 2026-10-18)
    "hex screw hole corner-up": (SE, "[(-along, across) for across, along in", "[(across, along) for across, along in"),
    "screw angles on a hex bar": (SE, "hex_bar=sp is not None and sp.kind == 'hex')", "hex_bar=False)"),
    "set screw: a captured nut's clearance hole": (SS, '"diameter": screws.clearance_diameter(size)}, screws.nut(size)',
                                                   '"diameter": screws.get(size).major_diameter}, screws.nut(size)'),
    "set screw: the old captured-nut box": (SS, '        "nut" if args.get(f"{prefix}hub_captured_nut") == "1" else "thread")',
                                            '        "thread")'),
    # spokes (ADR-010)
    "spokes: hub wall round the bore": (SF, "    if s['hub_od'] < bore + 2 * WALL - 1e-9:", "    if False:"),
    # (not "the web between hub and rim": _valid's MIN_WEB test is an early exit, as the void
    # builder refuses a web under 0.5 mm itself; with it gone nothing changes, so no test can fail)
    # the site: charging, the edge, bug reports
    "the STL is charged": (AP, "@app.route('/download/stl')\n@charges.charged('stl')\n", "@app.route('/download/stl')\n"),
    "edge: the secret must match": (EP, "return bool(self.secret) and hmac.compare_digest(got.encode(), self.secret.encode())",
                                    "return bool(got)"),
    "bug reports go to support@": (AP, "_smtp_send('support@cheapcadtools.com'", "_smtp_send('info@cheapcadtools.com'"),
    "bug reports: Reply-To only a single address": (AP, "    if reply_to and _ONE_ADDRESS_RE.match(reply_to):",
                                                    "    if reply_to:"),
    # refused settings: labelled, on the page's field, with a value (geometry/labels.py, 2026-10-21)
    "labels: the fix is a value, not the range's text": ("geometry/labels.py", '    return f"{v:g}"',
                                                         '    return f"{lo:g} to {hi:g}"'),
    "labels: the refusal names the page's field": ("geometry/labels.py", "    return SETTINGS[base][1].format(n=n)",
                                                   "    return key"),
    "labels: pulley 2's settings only in a drive": ("geometry/labels.py",
                                                    '    if prefix and not _on(args.get("dual")):\n        return False',
                                                    "    if False:\n        return False"),
    "labels: the agent API names the label": ("geometry/labels.py",
                                              'return f"{label(m.group(1))} ({m.group(1)}) " if base in SETTINGS else m.group(0)',
                                              "return m.group(0)"),
    "labels: downloads are checked": (AP, "(path.startswith('/download/') and not path.startswith('/download/result/'))",
                                      "False"),
    "labels: the page keeps the refusal's fix": ("templates/index.html", "fix: data.field && data.fix != null",
                                                 "fix: false && data.fix != null"),
    # belt heights: ISO 5296-1 Table 4a (2026-10-21)
    "belt height: MXL is ISO 5296's 1.14": (PG, '"aa": 0.254, "hs":  1.14,', '"aa": 0.254, "hs":  1.65,'),
    # the agent API's belt_teeth (for the Drive Train Designer, 2026-10-21)
    "belt_teeth sets the centre": ("agent.py", "    return dict(query, center_distance=_wire_number(centre))",
                                   "    return query"),
    "belt_teeth: a centre past the limit is refused": ("agent.py", "    if centre is None or centre > c_max:",
                                                       "    if centre is None:"),
    # cct_common 0.25.7's busy overlay (the owner, 2026-10-22; tests/browser/busy_ui.js drives it)
    "busy: Auto-fix closes the warnings at once": ("templates/index.html",
        "    const apply = fix => CCTBusy.applyFix(document.getElementById('dims-warn-row'), previewBox(),",
        "    const apply = fix => CCTBusy.applyFix(null, previewBox(),"),
    "busy: the warnings wait while a value is typed": ("templates/index.html",
        "  if (lines.length) refusals.show(showWarnings, ticket);", "  if (lines.length) showWarnings();"),
    "busy: a refusal of a value changed since never shows": ("templates/index.html",
        "  if (lines.length) refusals.show(showWarnings, ticket);", "  if (lines.length) refusals.show(showWarnings);"),
    "busy: the spoke panel of a value changed since never shows": ("templates/index.html",
        "  _spokeFitGate[n].show(() => _showSpokeFit(n, warn, fit), ticket);",
        "  _spokeFitGate[n].show(() => _showSpokeFit(n, warn, fit));"),
    # the test tooling (cct_common.testing)
    "tests: every suite run can record": ("pytest.ini", " -p cct_common.testing.record", ""),
    "tests: the caches cleared exist": ("pytest.ini", "exporters.step_worker_ss:_versions", "exporters.step_worker_ss:_nothing"),
    "tests: the page's template reaches its tests": ("tools/affected.py", 'TEST_RULES = [("templates/*",',
                                                     'TEST_RULES = [("nothing/*",'),
    "night: every browser harness runs": ("tools/nightly_test.py", "str(ROOT / 'tools' / 'harnesses.py')",
                                          "str(ROOT / 'tools' / 'nothing.py')"),
    "step: a hubless bore's key or flat reaches small_step": ("exporters/step_worker_ss.py",
        "    else:\n        # No hub: the bore's flat or key", "    elif False:\n        # No hub: the bore's flat or key"),
    "stl: one screw on a keyed hub, before its lobes": ("exporters/step_exporter.py",
        "return screws.set_screw_angles(1 if keyed else min(screw_count, 2)",
        "return screws.set_screw_angles(min(screw_count, 2)"),
    "idle: the start-up is work until the page has opened": ("templates/index.html", "let pageBusy = 1;",
                                                              "let pageBusy = 0;"),
    "idle: a fetch out keeps the page busy": ("templates/index.html",
        "    pageBusy++;\n    const k = ++n;", "    const k = ++n;"),
    "idle: a fetch in is no longer work": ("templates/index.html",
        "_fetch(...a).finally(() => { pageBusy--; _out.delete(k);", "_fetch(...a).finally(() => { _out.delete(k);"),
    "a blank belt height is its default": (AP, "belt_height   = max(1.0, _safe_float(args.get('belt_height'), 10.0))",
                                           "belt_height   = max(1.0, float(args.get('belt_height', 10.0)))",
        # the links and the 3D preview drop a blank number first; a STEP job's JSON reaches the reader
        {"catcher": "tests/test_api.py::test_a_blank_belt_height_in_a_json_design_takes_its_default"}),
    "a blank number downloads as its default": (AP, "                                           if not _labels.blank_number(k, v)])",
                                                "                                           ])"),
    "step: a metal flange's groove radius": ("exporters/step_worker_ss.py",
        "    _R_tr = R_OD - tooth_ht        # both kinds (the metal one's was unset: every metal flange STEP failed)\n\n    if flange_3dprint:\n",
        "\n    if flange_3dprint:\n        _R_tr = R_OD - tooth_ht\n"),
    # cct_common 0.26.0: the copy is a release, /api/health says which, the admin opens designs in the app
    "health: names its cct_common": (AP, "small_step='.'.join(map(str, ss)) if any(ss) else None, **health_fields())",
                                      "small_step='.'.join(map(str, ss)) if any(ss) else None)"),
    "admin: a design opens in the app": (AP, "download_failures=_failure_store, app_url='https://cheapcadtools.com/tools/pulleys')",
                                         "download_failures=_failure_store)"),
    "vendored: a copy edited in place fails": ("cct_common/forksafe.py", '    if hasattr(os, "register_at_fork"):',
                                               '    if hasattr(os, "register_at_fork") and True:',
                                               {"catcher": "tests/test_vendored.py::test_vendored_cct_common_is_released"}),
    "lanes: no venv folder is copied": (".gitignore", ".venv*/\n", ".venv/\n"),
    # the Windows small_step by path + sha256 (campaign 2026-11-17-small-step-windows-pin)
    "pin: the Windows small_step is the pinned bytes": ("exporters/small_step_pin.py",
        "PIN = ('0.34.0', '0c481a56", "PIN = ('0.34.0', '0c481a57"),
    "pin: the night runs the pinned small_step": ("tools/nightly_test.py",
        "from exporters.small_step_pin import EXE as SMALL_STEP  # noqa: E402\n",
        "SMALL_STEP = r'C:\\Users\\cmyer\\Documents\\small_step\\target\\x86_64-pc-windows-gnu\\release\\small_step.exe'\n"),
    # production's Linux small_step: its bytes and the minimum move together (the 0.25.0 pin, 2026-12-12)
    "pin: production ships the pinned Linux bytes": ("exporters/small_step_pin.py",
        "LINUX = ('0.25.0', 'b92d19de", "LINUX = ('0.25.0', 'b92d19df",
        {"catcher": "tests/test_small_step_windows_pin.py::test_production_ships_the_pinned_linux_build"}),
    "pin: the minimum is the version that ships": ("exporters/step_worker_ss.py",
        "SMALL_STEP_MIN_VERSION = (0, 25, 0)", "SMALL_STEP_MIN_VERSION = (0, 26, 0)",
        {"catcher": "tests/test_small_step_windows_pin.py::test_production_ships_the_pinned_linux_build"}),
    "backup: its run is counted": ("db_offsite_backup.py",
                                   '        with job_use(_env("DATABASE_URL"), "cct-db-backup", "backup"):',
                                   '        with __import__("contextlib").nullcontext():'),
    # the business settings win (cct_common 0.29.0; campaigns/2026-10-27-signup-grant-10.md, phase 3)
    "settings: the signup grant is the setting's": ("accounts_setup.py", "    accounts = AccountStore(tokens)\n",
                                                    "    accounts = AccountStore(tokens, signup_grant=20)\n"),
    "settings: the buy page is the setting's": (AP, "charges.attach(app, _accounts_state,  # per-export token charging",
                                                "charges.attach(app, _accounts_state, buy_url='/account/buy',  # per-export token charging"),
    "settings: the packs are the setting's": (AP, "        'paypal': PayPalConfig(env('PAYPAL_CLIENT_ID')",
        "        'packs': __import__('cct_common.payments').payments.DEFAULT_PACKS,\n        'paypal': PayPalConfig(env('PAYPAL_CLIENT_ID')"),
    "page: the Download window's prices are the offer's": ("templates/index.html",
        "tokens: tokensOn ? cctTokens.price(t.fmts[0][0]) : null", "tokens: tokensOn ? 2 : null"),
    "page: tokens.js asks at the site's root": ("templates/index.html", '<script src="/static/cct/tokens.js" data-api-base="/">',
                                                '<script src="/static/cct/tokens.js">'),
    "page: the shared layout loads": ("templates/index.html", '  <link rel="stylesheet" href="/static/cct/cct_layout.css">\n', ""),
    # the 3D view on createViewer, one failure one row (cct_common 0.31.1), the screw and nub checks
    "3D: dragging orbits the part's z": ("templates/index.html",
        "    THREE, OrbitControls, canvas, maxPixelRatio: 2,",
        "    THREE, OrbitControls: class extends OrbitControls { constructor(c, d) { const u = c.up.clone();"
        " c.up.set(0, 1, 0); super(c, d); c.up.copy(u); } }, canvas, maxPixelRatio: 2,"),
    "3D: Top keeps +y up": ("templates/index.html", "    snaps: { top: [[0, 0, 1], [0, 1, 0]],", "    snaps: { top: [0, 0, 1],"),
    "downloads: a dropped poll is asked again": ("templates/index.html",   # polling just stops
        "      if (++_pollErrors < 60) { _jobPollTimer = setTimeout(pollJobStatus, 1000); return; }",
        "      if (++_pollErrors < 60) { return; }"),
    "downloads: a failed job is reported with its id": ("templates/index.html",   # 0.31.1's order, undone
        "        _reportDlFailure({ status: job._lost ? 404 : null, error: (job._lost ? 'poll: ' : '') + (job.error || '') });\n"
        "        hideProgressModal();",
        "        hideProgressModal();\n"
        "        _reportDlFailure({ status: job._lost ? 404 : null, error: (job._lost ? 'poll: ' : '') + (job.error || '') });"),
    "downloads: a start the server kept isn't reported again": ("templates/index.html",
        "  e.kept = r.headers.get('X-CCT-Download-Failure') === 'kept';", "  e.kept = false;"),
    "screws: a new size starts the insert hole over": ("templates/index.html",
        "  document.getElementById(`hub${n}_screw_hole_dia`).value = '';\n  onHubChange(n);", "  onHubChange(n);"),
    "nubs: in the top flange's hole, the panel warns": (AP, "    if r_nubs > r_hole + 1e-4:", "    if True:"),
    "3D: Oblique stands back as it always did": ("templates/index.html", "oblique: VIEW_DIR, snapLength: 'asGiven',",
                                                 "oblique: VIEW_DIR,"),
    # My designs and the buy panel (cct_common 0.34.0, 0.35.0; off until the owner turns them on)
    "designs: a saved design is the whole design": ("templates/index.html",
        "  const d = Object.assign({}, designParams());", "  const d = Object.assign({}, buildParams());"),
    "designs: Open applies the design as Import does": ("templates/index.html",
        "    _applyUrlParams(p);\n    await onPitchChange();\n  } finally { d.done(); }",
        "    await onPitchChange();\n  } finally { d.done(); }"),
    "checkout: the buy panel gets Stripe's public key": (AP, "publishable_key=env('STRIPE_PUBLISHABLE_KEY')),",
                                                         "publishable_key=''),"),
    # cct_common 0.32's one hub-hole check (the owner's wording, 2026-10-30)
    "screws: a hole too big for the bore, the panel warns": (AP, "    if too_big is None:\n        return [], {}, []",
                                                             "    if True:\n        return [], {}, []"),
    "stl: a captured nut's hole is cut after a flange printed in place": (AP,   # the 11-01 night's [3]
        "    _cuts = [] if (_fl_3dp and not fp.get('top_separate')) else None",
        "    _cuts = None"),
    # 3D Print Compensation, 0 to 1.00 mm and each tooth keeps half its width (the owner, 2026-10-31, 11-02)
    "comp: more than the teeth take is refused": ("geometry/labels.py",
        "        if float(raw) > cap + 1e-9:", "        if False:"),
    "comp: each tooth keeps half its width": ("geometry/print_comp.py",
        "cap=tooth_width_mid(family, pitch, int(teeth)) / 4.0)", "cap=tooth_width_mid(family, pitch, int(teeth)) / 2.0)"),
    "comp: the shared range": ("agent.py", "max=COMPENSATION_MAX_MM, default=0,", "max=5, default=0,"),
    "comp: the agents' check holds the cap": ("agent.py", "        labels.compensation(query)\n", "        pass\n"),
    "comp: the range reads 1.00 mm": ("geometry/labels.py", 'TWO_PLACES = {"print_extra"}', "TWO_PLACES = set()"),
    "comp: the account's value takes each pulley's cap": ("templates/index.html",
        "cctTokens.clampCompensation(raw, caps[i])", "cctTokens.clampCompensation(raw)"),
    "screws: a captured nut's screw wider than its key slot warns": (AP,   # the 11-03 live download
        "or screw.hole['diameter'] <= kw_w + 1e-9:\n        return none", "or True:\n        return none"),
    "screws: the key slot's second Auto-fix is offered": (AP,   # the owner, 2026-11-04: (a) or (b)
        "                offer('b', slot_a, slot_a_changes, slot_b, slot_b_changes)\n", "                pass\n"),
    # small_step 0.18.3's nut_lobe_past_flange_flat; the owner, 2026-11-05: up to three Auto-fixes
    "screws: a nut's lobe at the tooth tips under a printed flange warns": (AP,
        "    if reach <= hub_od / 2 + 1e-6 or reach < r_od - 1e-6:\n        return [], []",
        "    if True:\n        return [], []"),
    "screws: a separate top flange leaves the nut's lobe alone": (AP,
        "    if not fp['flange_3dprint'] or fp['top_separate'] or fp['nubs_enabled']:",
        "    if not fp['flange_3dprint'] or fp['nubs_enabled']:"),
    "auto-fix: a third fix is offered": (AP,
        "                        + [other_way(a) for a in alts.values() if a['set']])",
        "                        + [other_way(a) for a in list(alts.values())[:1] if a['set']])"),
    # the other ways out the owner approved, 2026-11-05 (1-6): each one offered
    "auto-fix: a slot offers a smaller screw": (AP,
        "                                ) if smaller_fits else ({}, [])", "                                ) if False else ({}, [])"),
    "auto-fix: a nut's pocket offers a threaded hole": (AP,
        "                                  ) if ss is not None and ss.hold == 'nut' else ({}, [])",
        "                                  ) if False else ({}, [])"),
    "auto-fix: the hub the other warning needs comes back with (b)": (AP,
        "                        offer('b', {}, [], other[0], other[1])", "                        pass"),
    "auto-fix: a short hub offers a smaller screw": (AP,
        "            if short_fix and short_b:", "            if False:"),
    "auto-fix: a flange on the spoke rim offers spokes off": (AP,
        "                        offer('b', rim_fix, rim_changes, off, off_changes)", "                        pass"),
    "auto-fix: a spline near the root offers more teeth": (AP,
        "            if reach > root_d - 2.0:         # more teeth", "            if False:         # more teeth"),
    "auto-fix: flanges on the smaller pulley first": (AP,
        "                small, other = (1, 2) if t1 <= t2 else (2, 1)", "                small, other = (1, 2)"),
    "auto-fix: few teeth in mesh offers more teeth": (AP,
        "                if len(mesh) > 1:", "                if False:"),
    # one version number (baseline finding 5, the owner 2026-11-04): the release bumps version.txt too
    "release: version.txt is the app's version": ("tools/release.py",
        "    ('version.txt', r\"^()(\\d+\\.\\d+\\.\\d+)(\\r?)$\"),   # \\r: a CRLF checkout (autocrlf) keeps its ending\n", ""),
    "release: version.txt's line ending is kept": ("tools/release.py",
        "    ('version.txt', r\"^()(\\d+\\.\\d+\\.\\d+)(\\r?)$\"),", "    ('version.txt', r\"^()(\\d+\\.\\d+\\.\\d+)()$\"),"),
    # cct_common 0.58.0: an agent's options carry the API's names (hub_retention was none)
    "auto-fix: a threaded hole is hub_screw_hold to an agent": ("agent.py",
        '            out[f"{pfx}hub_screw_hold"] = HOLD_OF_RETENTION[value]',
        '            out[f"{pfx}hub_{rest}"] = value'),
    "screws: a hub too short for its screw warns": (AP,   # the owner's option b, 2026-11-02
        "    if hub_h >= need - 1e-9:\n        return none", "    if True:\n        return none"),
    # the owner's "pulley hub-short 1", 2026-11-25: small_step's hole + 1 mm, the field's steps, no set screw
    "screws: a short hub counts small_step's hole + 1 mm": (AP,
        "    if screw.hold != 'nut':\n        hole = screw.hole", "    if False:\n        hole = screw.hole"),
    "auto-fix: a short hub's height is on the field's steps": (AP,
        "        up = math.ceil(round(need / HUB_HEIGHT_STEP, 6) - 1e-9) * HUB_HEIGHT_STEP", "        up = need"),
    "auto-fix: a short hub offers no set screw": (AP,
        "            if short_fix and short_c and not alts['c']['set']:", "            if False:"),
    "agent: no set screw is no screws": ("agent.py",
        '        elif kind == "hub" and rest == "retention" and value == "none":', '        elif False:'),
    "random: only a short hub skips the STEP volume check": ("tests/test_nightly_random.py",   # option c, 2026-11-04
        "    return any(w.startswith(f'{who}Hub height too short') for w in warnings)",
        "    return any('Hub height too short' in w for w in warnings)"),
    "screws: a captured nut is checked on a flat or key too": (AP,   # the 11-01 night's design
        "(not keyed or screw.hold == 'nut')", "(not keyed)"),
    "screws: the hole's bore is the pulley's own": (AP, "    bore_mm = _parse_stl_params(args, '2' if pfx else '1')[3]\n    too_big",
                                                    "    bore_mm = 50.0\n    too_big"),
    # cct_common 0.36-0.54 (all behind settings that are off): the report store, printer settings
    "reports: kept as this app's": (AP, "app_version=APP_VERSION, app='pulleys', account_id=_reporter())",
                                    "app_version=APP_VERSION, account_id=_reporter())"),
    "reports: the account only with my_reports": (AP, "or not my_reports_on(_accounts_state.tokens.path):",
                                                  "or False:"),
    "printer: a value changed here stays": ("templates/index.html", "      if (Number(el.value) === 0) el.value = Number(mm);",
                                            "      el.value = Number(mm);"),
    "printer: after the start-up restore": ("templates/index.html",
        "  _pageStarted = true;                            // the account's printer settings may land now",
        "  _pageStarted = false;                           // the account's printer settings may land now"),
    "designs: a saved design opens after the start-up restore": ("templates/index.html",
        "  if (_pageStarted) _applyDesign();\n});", "  _applyDesign();\n});"),
    "printer: both pulleys": ("templates/index.html", "['print_extra', 'p2_print_extra'].forEach", "['print_extra'].forEach"),
    "idle: the spline's fitted figures are work until they come": ("templates/index.html",
        "_splineFitTimer[n] = later(async () => {", "_splineFitTimer[n] = setTimeout(async () => {"),
    "idle: a typed OD is work until it runs": ("templates/index.html",
        "if (n === 1) { cancelLater(odTimer1); odTimer1 = later(",
        "if (n === 1) { clearTimeout(odTimer1); odTimer1 = setTimeout("),
    "night: a skip fails the night":("tests/conftest.py", "    if reason not in NIGHT_SKIPS:", "    if False:"),
    # the test Postgres on msi (CCTCommon's run, 2026-11-07)
    "tests: no test URL carries the Postgres password": ("tests/conftest.py",
        "    return urlunsplit(parts._replace(netloc=f\"{userinfo.split(':', 1)[0]}@{hostport}\"))",
        "    return url"),
    "tests: a pool left on a test schema fails": ("tests/conftest.py", "    if left:\n", "    if False:\n"),
    # its other name (the owner, 2026-11-16: horizontal expansion, set in most slicers)
    "help: compensation is also horizontal expansion": ("static/2d_advanced_help.html",
        "It is also called\n<em>horizontal expansion</em>, which most 3D printer slicers can set.", ""),
    "agent: compensation is also horizontal expansion": ("agent.py",
        '(also called horizontal expansion, which most "\n          "3D printer slicers can set)', ""),
    "help: the picture says to set it in one place": ("static/help/print_comp.svg",
        ">which is a negative horizontal expansion in most slicers.</text>", "></text>"),
    "release: +0.0.1": ("tools/release.py", "    return f'{a}.{b}.{c + 1}'", "    return f'{a}.{b + 1}.{c}'"),
    # a set screw wider than its D-flat is warned of before STEP refuses it (gap 57; the owner's "5, I approve", 2026-11-16)
    "dims: a screw wider than the D-flat warns": ("app.py",
        "    if reach < half_w - screws.WELD_TOL:\n        return [], []\n",
        "    if True:\n        return [], []\n"),
    # a captured nut STEP builds across the flat says nothing (the 2026-11-17 smoke: two samples warned)
    "dims: a captured nut across the D-flat says nothing": ("app.py",
        "    if screw.hold == 'nut' and kw_w <= 0 and reach < bore_r - 0.05:\n",
        "    if False:\n",
        {"catcher": "tests/test_screw_wider_than_flat.py::test_the_published_d_flat_samples_check_clean"}),
    # the pools closed at exit, not by their __del__ at 3.14's finalization (2.0.38's night, 2026-11-17);
    # cct_common's own hook since 0.62.10 (a vendored break: its catcher declared)
    "app: database pools closed at exit": ("cct_common/sqlite_db.py",
        "atexit.register(close_pools)\n", "pass\n",
        {"catcher": "tests/test_db_pools_at_exit.py::test_the_close_runs_when_the_process_exits"}),
    # the deploy's own revision gets the traffic (GearBeltChain's two releases, 2026-11-09; Gear's 3c27daf)
    "release: the deploy follows the newest created revision": ("tools/release.py",
        "        rev = s.get('latestCreatedRevisionName')", "        rev = s.get('latestReadyRevisionName')"),
    "release: the deploy waits for the status to see it": ("tools/release.py",
        " and s.get('observedGeneration') == d.get('metadata', {}).get('generation'):", ":"),
    "release: the new revision is not the one before": ("tools/release.py",
        "        if rev and rev != before and s.get(", "        if rev and s.get("),
    "release: the moved traffic is waited for": ("tools/release.py", "        wait_serving(name, rev)\n", "        pass\n"),
    # every balance kept through a deploy (the owner, 2026-10-31)
    "release: the ledger read again after the deploy": ("tools/release.py",
        "        bad = smoke(name, new, revs[name]) + ledger_kept(name, url, upto, held)",
        "        bad = smoke(name, new, revs[name])"),
    "release: the ledger as of before the deploy": ("tools/release.py",
        "'SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE ts < %s'",
        "'SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE ts < %s OR TRUE'"),
    # the smoke test holds the new revision's small_step (2026-11-02, campaign small-step-linux-binaries)
    "release: a small_step below the minimum fails the smoke test": ("tools/release.py",
        "    if not got or have < small_step_min():", "    if not got:"),
    "release: the smoke test asks the new revision's small_step": ("tools/release.py",
        "    bad += small_step_check(name, version, base)\n", ""),
    # roundtrip_ui in a slice a lane (faster tests, the owner 2026-10-20 "(c)"; 21 of 21 min, 11-06)
    "harnesses: the slices are every design": ("tools/harnesses.py",
        "    cuts = [total * i // k for i in range(k + 1)]", "    cuts = [total * i // k for i in range(k)] + [total - 1]"),
    "harnesses: each slice runs": ("tools/harnesses.py",
        "    runs = [(h, label, args) for h in names for label, args in slices(h, n)]",
        "    runs = [(h, h, []) for h in names]"),
    "roundtrip_ui: a slice starts at its first design": ("tests/browser/roundtrip_ui.js",
        "  for (let d = FIRST; d < FIRST + DESIGNS; d++) {", "  for (let d = 0; d < FIRST + DESIGNS; d++) {"),
    # the old add-ins' licensing routes stay retired (the owner's "licensing a", 2026-12-01)
    "licensing: the old add-ins' routes are not registered": ("app.py",
        "register_download_signal(app)  # default download_prefix='/download/' already matches\n",
        "register_download_signal(app)  # default download_prefix='/download/' already matches\n"
        "from cct_common.licensing import register_licensing_routes as _rl\n"
        "_rl(app, admin_secret='', log_dir=_LOG_DIR, email_sender=_smtp_send)\n"),
    # the add-ins' download and trial routes stay gone (the owner, 2026-12-17)
    "add-in: the old download and trial routes are not registered": (AP,
        "# every request (dxf_exporter was never imported).\n",
        "# every request (dxf_exporter was never imported).\n"
        "app.add_url_rule('/api/trial/status', 'api_trial_status', lambda: {'count': 0})\n",
        {"catcher": "tests/test_addin_routes_retired.py::test_the_old_addin_routes_answer_404"}),
    # a page that never settles says what was out (the owner's "pulley night diag b", 2026-11-30)
    "stall report: a finished request is no longer out": ("tests/browser/lib/stall_report.js",
        "        case 'Network.loadingFinished':\n", ""),
    "stall report: each request's age": ("tests/browser/lib/stall_report.js",
        "ageS: (at - r.sent) / 1000,", "ageS: 0,"),
    "stall report: the failure quotes the server's log": ("tests/browser/lib/stall_report.js",
        "                                 log: logTail(logFile) }));", "                                 log: logTail(null) }));"),
    # the msi night of 2026-12-17: parity_ui sat 30 min with no output, logged as "exit 1"
    "harnesses: a harness stopped for time is reported as stopped": ("tools/harnesses.py",
        "    timed_out = time_up.is_set()", "    timed_out = not timer.is_alive()",
        {"catcher": "tests/test_harness_deadlines.py::test_a_harness_stopped_for_time_is_reported_as_stopped"}),
    "stall report: a promise with no answer fails": ("tests/browser/lib/stall_report.js",
        "    timer = setTimeout(() => reject(new Error(typeof why === 'function' ? why() : why)), ms);",
        "    timer = null;",
        {"catcher": "tests/test_harness_deadlines.py::test_a_promise_with_no_answer_fails_saying_what_it_waited_on"}),
    "stall report: an answered promise leaves no timer": ("tests/browser/lib/stall_report.js",
        "  return Promise.race([promise, late]).finally(() => clearTimeout(timer));",
        "  return Promise.race([promise, late]);",
        {"catcher": "tests/test_harness_deadlines.py::test_an_answered_promise_keeps_its_value_and_leaves_no_timer"}),
    "parity_ui: every Chrome call has a deadline": ("tests/browser/parity_ui.js",
        "    return within(new Promise(r => { pending.set(i, r); ws.send(",
        "    return (new Promise(r => { pending.set(i, r); ws.send(",
        {"catcher": "tests/test_harness_deadlines.py::test_parity_ui_puts_a_deadline_on_every_chrome_call_and_on_its_run"}),
    "parity_ui: the whole run has a limit": ("tests/browser/parity_ui.js",
        "const runLimit = setTimeout(() => stopped(", "const runLimit = null && setTimeout(() => stopped(",
        {"catcher": "tests/test_harness_deadlines.py::test_parity_ui_puts_a_deadline_on_every_chrome_call_and_on_its_run"}),
    "harnesses: the stall module reaches parity_ui": ("tools/affected.py",
        '["roundtrip_ui", "parity_ui"]', '["roundtrip_ui"]',
        {"catcher": "tests/test_harness_deadlines.py::test_the_module_reaches_parity_ui"}),
    "harnesses: a harness is told its server's log": ("tools/harnesses.py",
        "['node', f'tests/browser/{name}.js', base, *args], with_log(env, folder), results)",
        "['node', f'tests/browser/{name}.js', base, *args], env, results)"),
    "roundtrip_ui: every CDP message reaches the tracker": ("tests/browser/roundtrip_ui.js",
        "    requests.event(m);\n", ""),
    # FRC gaps 3 and 5 (the owner's "gaps recs", 2026-12-02)
    "face width: left out, the agents' face is the standard's": ("agent.py",
        '    if query.get("clearance_height") not in (None, ""):\n',
        '    if query.get("clearance_height") not in (None, "") or True:\n'),
    "face width: a value sent is kept": ("agent.py",
        '    if query.get("clearance_height") not in (None, ""):\n',
        '    if False and query.get("clearance_height") not in (None, ""):\n'),
    "comp: every bore grows in the STL": ("exporters/step_exporter.py",
        "    if printed and print_mm and print_mm > 0.0:      # square to every face, corners kept sharp\n",
        "    if False:\n"),
    "comp: the set-screw hole grows": ("exporters/step_exporter.py",
        'radius=hole["diameter"] / 2.0 + grow, height=length', 'radius=hole["diameter"] / 2.0, height=length'),
    "comp: a flange's bore grows with the pulley's": ("exporters/flange_exporter.py",
        "                             printed=True, print_mm=print_mm)\n", "                             printed=True)\n"),
    # every harness's Chrome starts without component updates (the owner's "msi a", 2026-12-02)
    "chrome flags: no component updates": ("tests/browser/lib/chrome_flags.js",
        "  '--disable-component-update',\n", ""),
    "chrome flags: every harness takes the shared list": ("tests/browser/roundtrip_ui.js",
        "const chrome = spawn(CHROME, [...CHROME_FLAGS, ...SOFTWARE_GL,",
        "const chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', ...SOFTWARE_GL,"),
    # ...and without the shell's window check or the hidden-renderer slowing (the owner's
    # "chrome flags a", 2026-12-08)
    "chrome flags: no window-occlusion check": ("tests/browser/lib/chrome_flags.js",
        "  '--disable-features=CalculateNativeWinOcclusion',\n", "",
        {"catcher": "tests/test_chrome_flags.py::test_the_shared_flags_keep_chrome_off_the_shell"}),
    "chrome flags: a harness can't undo the shared features": ("tests/browser/roundtrip_ui.js",
        "  `--user-data-dir=${profile}`, '--window-size=1500,1000', 'about:blank']);",
        "  `--user-data-dir=${profile}`, '--window-size=1500,1000', '--disable-features=Translate', 'about:blank']);",
        {"catcher": "tests/test_chrome_flags.py::test_every_harness_starts_chrome_with_the_shared_flags"}),
    # measure first ships dark (cct_common 0.62.0): both switches off until the owner turns them on
    "measure: the page carries the tag": ("templates/index.html",
        '  {{ cct_analytics() if cct_analytics is defined else "" }}\n', "\n"),
    # Since 0.62.5 every Jinja environment has an empty cct_analytics from the import, so the
    # template's guard breaking into a bare call fails nothing; the default is what keeps a page
    # without accounts tag-free (the owner, 2026-11-15: "bevel a for all"). Removing the line
    # would fail nothing here either (the guard stays), so the break makes the default a tag.
    "measure: no tag without accounts": ("cct_common/__init__.py",
        '    _JINJA_NAMESPACE.setdefault("cct_analytics", _no_analytics)',
        '    _JINJA_NAMESPACE.setdefault("cct_analytics", lambda: \'<script async '
        'src="https://www.googletagmanager.com/gtag/js?id=GT-5DFRBV7T"></script>\')',
        {"catcher": "tests/test_measure_off.py::test_without_accounts_the_page_renders_with_neither"}),
    # cct_common 0.99.0, the owner's "cookies b": with the switches on, no cct_src before "Allow
    # analytics" (vendored break: the consent gate always says yes)
    "measure: no source cookie before consent": ("cct_common/measure.py",
        '    """The current request\'s visitor allowed analytics (0.99.0); False outside a request."""\n',
        '    """The current request\'s visitor allowed analytics (0.99.0); False outside a request."""\n'
        '    return True\n',
        {"catcher": "tests/test_measure_off.py::test_switched_on_a_visitor_who_has_not_allowed_analytics_keeps_no_cookie"}),
    # cct_common 0.67.0: the website's newsletter box on this app's account routes (vendored breaks)
    "newsletter box: off, the sign-up is a 404": ("cct_common/newsletter_site.py",
        '        if not opt_in_on():\n            return _cors(jsonify({"error": "not found"})), 404',
        '        if False:\n            return _cors(jsonify({"error": "not found"})), 404',
        {"catcher": "tests/test_newsletter_site_route.py::test_off_the_routes_are_404s_and_nothing_is_sent"}),
    "newsletter box: CORS only the two www origins": ("cct_common/newsletter_site.py",
        "        if origin in CORS_ORIGINS:", "        if origin:",
        {"catcher": "tests/test_newsletter_site_route.py::test_cors_answers_only_the_two_www_origins"}),
    # UXReview 2026-12-12, the owner's "ux pulley rec": batch A (B3, M1, B2, B4)
    "bore wall: a bore too near the root is warned": (AP,
        "    if bore <= 0 or wall >= BORE_WALL_MM - 1e-6:\n        return [], []",
        "    if True:\n        return [], []",
        {"catcher": "tests/test_bore_wall.py::test_a_bore_through_the_root_is_warned_with_two_ways_out"}),
    "bore wall: the least wall is 1.5 mm (pulley wall b)": (AP, "BORE_WALL_MM = 1.5\n", "BORE_WALL_MM = 1.0\n",
        {"catcher": "tests/test_bore_wall.py::test_a_1_2_mm_wall_is_too_thin"}),
    "bore wall: a keyway counts to its corners": (AP,
        "        return 2 * math.hypot(bore_mm / 2 + keyway_h_mm, keyway_w_mm / 2)\n    return bore_mm",
        "        return bore_mm\n    return bore_mm",
        {"catcher": "tests/test_bore_wall.py::test_a_keyway_counts_to_its_corners"}),
    "bore wall: two ways to more teeth take the more": (AP,
        "            elif k.endswith('teeth') and k in kept and kept[k] != v:",
        "            elif False:",
        {"catcher": "tests/test_bore_wall.py::test_two_ways_to_more_teeth_on_one_pulley_take_the_more"}),
    "metal flange: a hub past the tooth tips is warned": (AP,
        "    if hub_od <= bore or hub_od / 2 < r_od - 1e-6:\n        return [], []",
        "    if True:\n        return [], []",
        {"catcher": "tests/test_metal_top_flange.py::test_a_hub_wider_than_the_tips_under_a_metal_flange_is_warned"}),
    "metal flange: no narrower hub that leaves the bore no wall": (AP,
        "    if hub_key not in fix_set and new_hub - bore >= 2 * HUB_WALL_MM - 1e-9:",
        "    if hub_key not in fix_set:",
        {"catcher": "tests/test_metal_top_flange.py::test_no_narrower_hub_when_it_would_not_hold_the_bore"}),
    "hub: a size nobody typed follows the bore": ("templates/index.html",
        "    _hubFollows(hubOdEl, bore * 2);\n", "",
        {"catcher": "tests/test_hub_follows_bore.py::test_a_bore_change_moves_the_hub_nobody_typed"}),
    "hub: a height nobody typed follows the set screw": ("templates/index.html",
        "    _hubFollows(heightEl, Math.max(10, parseFloat(heightEl.min) || 0));\n", "",
        {"catcher": "tests/test_hub_follows_bore.py::test_a_height_nobody_typed_follows_the_set_screw"}),
    "bore limit: from the root, 1.5 mm of wall a side": ("templates/index.html",
        "    bore_max   = root_d - 3;", "    bore_max   = od - 1;",
        {"catcher": "tests/test_hub_follows_bore.py::test_the_bore_limit_line_measures_from_the_root"}),
    "agents: a printed top flange is made in place": (AP,
        "args.get(f'{prefix}flange_top_separate', '0') == '1',", "args.get(f'{prefix}flange_top_separate', '1') == '1',",
        {"catcher": "tests/test_agent.py::test_flange_supports_and_nubs_reach_the_stl"}),
    "agents: the files list says the top flange is in place": ("agent.py",
        'separate = query.get(f"{pfx}flange_top_separate", "0") == "1"',
        'separate = query.get(f"{pfx}flange_top_separate", "1") == "1"',
        {"catcher": "tests/test_agent.py::test_a_printed_top_flange_is_made_in_place_by_default"}),
    # UXReview 2026-12-12, the owner's "ux pulley rec": batch B (M2, M3, M9)
    "sections: each card's arrow says if it is open": ("templates/index.html",
        "  _arrowWatch.observe(a, { attributes: true, attributeFilter: ['class'] });", "  ;",
        {"catcher": "tests/test_section_buttons.py::test_every_arrow_is_a_named_button_with_its_state"}),
    "sections: each card's arrow is a named button": ("templates/index.html",
        'aria-expanded="true" aria-label="Spline settings">', 'aria-expanded="true">',
        {"catcher": "tests/test_section_buttons.py::test_every_arrow_is_a_named_button_with_its_state"}),
    "sections: the header checkboxes are named": ("templates/index.html",
        '<input type="checkbox" id="flange1_enabled" aria-label="Flanges"', '<input type="checkbox" id="flange1_enabled"',
        {"catcher": "tests/test_section_buttons.py::test_the_header_checkboxes_and_the_3d_switch_are_named"}),
    "3D mode: the switch is named": ("templates/index.html",
        'id="feature_build" role="switch" aria-label="3D mode"', 'id="feature_build"',
        {"catcher": "tests/test_section_buttons.py::test_the_header_checkboxes_and_the_3d_switch_are_named"}),
    "3D mode: 2D says where STEP is": ("templates/index.html",
        '<div class="hub-info fb-2d" id="step-in-3d">', '<div class="hub-info fb-2d hidden" id="step-in-3d-gone">',
        {"catcher": "tests/test_section_buttons.py::test_2d_says_where_step_is"}),
    "echo: the check says the bore and hub built": (AP, "            p['bore'] = e_bore\n", "            pass\n",
        {"catcher": "tests/test_iso_keys.py::test_the_check_echoes_what_is_built"}),
    "echo: the readout shows them": ("templates/index.html", "  ['bore',                   'Bore'],\n", "",
        {"catcher": "tests/test_iso_keys.py::test_the_readout_has_the_rows"}),
    "iso key: agents ask for one": ("agent.py",
        '        out[f"{pfx}hub_keyway_w"], out[f"{pfx}hub_keyway_h"] = _wire_number(w), _wire_number(h)',
        '        pass',
        {"catcher": "tests/test_iso_keys.py::test_agents_ask_for_an_iso_keyway"}),
    "iso key: the page's table is the server's": ("geometry/iso_keys.py", "    (12, 4, 1.8, 0.16),",
        "    (12, 4, 1.9, 0.16),",
        {"catcher": "tests/test_iso_keys.py::test_the_page_and_the_server_share_one_iso_773_table"}),
    # the owner's "pulley dxf a", 2026-12-12: a zip with a bad setting is refused at once (bundles.py)
    "zip: a bad setting is refused before the job": ("bundles.py", "    refuse_bad_settings(app)\n", "",
        {"catcher": "tests/test_charging.py::test_bundle_refuses_a_bad_setting_at_once"}),
    "zip: a setting refusal is not a failed download": ("bundles.py",
        "                g.cct_download_failure_recorded = True\n", "",
        {"catcher": "tests/test_charging.py::test_bundle_refuses_a_bad_setting_at_once"}),
    # cct_common 0.69.0: a failed download's row says whether a browser asked (vendored break)
    "download failures: a scanner is not a browser": ("cct_common/download_failures.py",
        '    return 1 if BROWSER_MARK in (request.headers.get("User-Agent") or "") else 0',
        '    return 1',
        {"catcher": "tests/test_download_failures.py::test_a_row_says_whether_a_browser_asked"}),
    "measure: no hard-coded gtag": ("templates/index.html",
        '  {{ cct_analytics() if cct_analytics is defined else "" }}\n',
        '  <script async src="https://www.googletagmanager.com/gtag/js?id=GT-5DFRBV7T"></script>\n'
        '  {{ cct_analytics() if cct_analytics is defined else "" }}\n'),
    # 0.99.0 rewrote tag(): analytics_tag is read into tag_ (the banner's config; GA only after "Allow
    # analytics"), so the break moved there (Controller's ruling 2026-12-14: an anchor the sync moved)
    "measure: no gtag script with analytics_tag off": ("cct_common/measure.py",
        '        tag_ = tag_on(path)\n', '        tag_ = True\n',
        {"catcher": "tests/test_measure_off.py::test_switches_off_no_gtag_and_a_ref_sets_no_cookie"}),
    "measure: no cct_src cookie with source_capture off": ("cct_common/measure.py",
        "        if (ref or src) and capture_on_for_request(path):", "        if (ref or src):"),   # 0.80.0's line
    "measure: the app turns analytics_tag on": ("accounts_setup.py",
        "    state.tokens, state.accounts, state.healthy = tokens, accounts, True\n",
        "    state.tokens, state.accounts, state.healthy = tokens, accounts, True\n"
        "    from cct_common.settings import settings_for; settings_for(tokens.path).set('analytics_tag', True, by='x')\n"),
    "measure: the app turns source_capture on": ("accounts_setup.py",
        "    state.tokens, state.accounts, state.healthy = tokens, accounts, True\n",
        "    state.tokens, state.accounts, state.healthy = tokens, accounts, True\n"
        "    from cct_common.settings import settings_for; settings_for(tokens.path).set('source_capture', True, by='x')\n"),
    # the Worker sends each tool to its own service (Printed Bearing's launch, 2026-11-16)
    "worker: printed bearings goes to its service": ("site/worker-cloudrun.js",
        "      return toApp(request, env, PRINTEDBEARINGS, path.slice('/tools/printed-bearings'.length), url);",
        "      return toApp(request, env, PULLEYS, path, url);"),
    "worker: a bare slug gets its trailing slash": ("site/worker-cloudrun.js",
        "      return Response.redirect(`${url.origin}/tools/printed-bearings/${url.search}`, 301);",
        "      return fetch(request);"),
    # E-Box's invite-only private test (the owner's "private test go", 2026-12-03)
    "worker: e-box goes to ebox-test": ("site/worker-cloudrun.js",
        "      return toApp(request, env, EBOX_TEST, path.slice('/tools/ebox'.length), url);",
        "      return toApp(request, env, EBOX_TEST, path, url);"),
    "worker: e-box's bare slug gets its trailing slash": ("site/worker-cloudrun.js",
        "      return Response.redirect(`${url.origin}/tools/ebox/${url.search}`, 301);",
        "      return Response.redirect(`${url.origin}/tools/ebox/`, 301);"),
    # PCB Importer's online library behind the same Access list (the owner's go, 2026-12-09)
    "worker: pcb importer goes to pcbimporter-test": ("site/worker-cloudrun.js",
        "      return toApp(request, env, PCBIMPORTER_TEST, path.slice('/tools/pcb-importer'.length), url);",
        "      return toApp(request, env, PCBIMPORTER_TEST, path, url);"),
    "worker: pcb importer's bare slug gets its trailing slash": ("site/worker-cloudrun.js",
        "      return Response.redirect(`${url.origin}/tools/pcb-importer/${url.search}`, 301);",
        "      return Response.redirect(`${url.origin}/tools/pcb-importer/`, 301);"),
    # Motor Mount Designer's launch (the owner's "Release and deploy tonight", 2026-12-15)
    "worker: motor mounts goes to its service": ("site/worker-cloudrun.js",
        "      return toApp(request, env, MOTORMOUNTS, path.slice('/tools/motor-mounts'.length), url);",
        "      return toApp(request, env, MOTORMOUNTS, path, url);"),
    "worker: motor mounts' bare slug gets its trailing slash": ("site/worker-cloudrun.js",
        "      return Response.redirect(`${url.origin}/tools/motor-mounts/${url.search}`, 301);",
        "      return Response.redirect(`${url.origin}/tools/motor-mounts/`, 301);"),
    # a spline or hex bore's top ring starts off on the page, as in the connector (the owner's
    # "ring default off", 2026-12-04)
    "ring: the top ring box starts unticked": ("templates/index.html",
        '<input type="checkbox" id="spline{{ n }}_ring_top" onchange=',
        '<input type="checkbox" id="spline{{ n }}_ring_top" checked onchange=',
        {"catcher": "tests/test_ring_default.py::test_the_top_ring_box_starts_unticked"}),
    "ring: a link without a ring opens with none": ("templates/index.html",
        "_oldRing(n, p.get(`${pre}spline_ring`) ?? 'none');",
        "_oldRing(n, p.get(`${pre}spline_ring`));",
        {"catcher": "tests/test_ring_default.py::test_a_link_without_a_ring_opens_with_none"}),
    # the page names only the app's routes (crawlers fetched the async map's ghosts, 2026-12-05)
    "page: every route it names is the app's": ("templates/index.html",
        "    'all-step': '/api/download/all-step-async',     // DXF and SVG download at once",
        "    'all-dxf': '/api/download/all-dxf-async',\n"
        "    'all-step': '/api/download/all-step-async',     // DXF and SVG download at once",
        {"catcher": "tests/test_page_routes.py::test_every_route_the_page_names_is_the_apps"}),
    # past Cloud Run's 32 MiB cap (cct_common 0.59.0; Worm's 47.7 MiB zip, 2026-11-06)
    "streaming: a large response goes out in pieces": (AP,
        "_stream_large = stream_large_responses(app)", "_stream_large = stream_large_responses(Flask(__name__))"),
    "release: pulley-test fetches a file over the cap": ("tools/release.py",
        "        bad += large_file_check(name, base)\n", ""),
    "release: a cut large file fails": ("tools/release.py", "    if len(body) != whole:", "    if False:"),
    "release: a file under the cap proves nothing": ("tools/release.py",
        "    if len(body) <= CLOUD_RUN_CAP:", "    if False:"),
    # Import through cct_common 0.57.0's import_meta (the owner approved pure STL, 2026-11-05)
    "import: a pure STL's key opens the account's saved design": (AP,
        "    if found['saved']:\n        if found['saved'].get('app')", "    if False:\n        if found['saved'].get('app')"),
    "import: another tool's saved design is turned away": (AP,
        "        if found['saved'].get('app') not in (None, 'pulleys'):", "        if False:"),
    # small_step 0.18.4 prints the same maths on both builds: the Linux check is exact again
    "linux check: a last digit is a difference by default": ("tools/linux_binary_check.py",
        "    if not tolerant:\n        return None, 0.0\n", ""),
    "linux check: no WSL is nothing compared, not a difference": ("tools/linux_binary_check.py",
        "'no reason given'})\")\n        return 2", "'no reason given'})\")\n        return 1"),
    "health: names the running small_step": (AP,
        "small_step='.'.join(map(str, ss)) if any(ss) else None,", "small_step=None,"),
    # the owner's "pulley impossible a", 2026-12-13: leaving the page releases the WebGL context;
    # since cct_common 0.98.0 the shared viewer does it (CCTCommon keeps these two lines as they are)
    "leave: the page releases WebGL when it is left": ("cct_common/static/cct_viewer3d.js",
        '    window.addEventListener("pagehide", (e) => {', '    window.addEventListener("pagehidden", (e) => {',
        {"catcher": "tests/test_leave_releases_webgl.py::test_the_page_listens_for_leaving"}),
    "leave: the back/forward cache keeps the 3D view": ("cct_common/static/cct_viewer3d.js",
        "      if (e.persisted || gone) return;", "      if (gone) return;",
        {"catcher": "tests/test_leave_releases_webgl.py::test_leaving_for_good_releases_the_context_and_the_cache_keeps_it"}),
    # design 1007's stall cured: the page draws on demand (cct_common 0.98.0; the 2026-12-14 profile)
    "3D: the view is made on demand": ("templates/index.html", "    onDemand: true,\n", "\n",
        {"catcher": "tests/test_draw_on_demand.py::test_the_view_is_made_on_demand"}),
    "3D: a Turn step asks for its frame": ("templates/index.html",
        "  if (threeViewer) threeViewer.requestRender();       // moved in place: draw it\n", "",
        {"catcher": "tests/test_draw_on_demand.py::test_what_the_page_moves_in_place_asks_for_a_frame"}),
    "3D: the picker asks for a frame": ("templates/index.html",
        "  threeViewer.requestRender();                       // shown or hidden in place: draw it\n", "",
        {"catcher": "tests/test_draw_on_demand.py::test_what_the_page_moves_in_place_asks_for_a_frame"}),
    "3D: the Turn's tick draws its frame": ("templates/index.html", "      return true;\n    },\n  });", "    },\n  });",
        {"catcher": "tests/test_draw_on_demand.py::test_what_the_page_moves_in_place_asks_for_a_frame"}),
    "preview: a bore past the root refuses in the check's words": ("app.py",
        "        return _api_error(_why_no_preview(request.args) or f'Error generating STL preview: {e}')",
        "        return _api_error(f'Error generating STL preview: {e}')",
        {"catcher": "tests/test_preview_refusal_words.py::test_a_bore_past_the_root_refuses_in_the_checks_words"}),
    # the owner's "pulley roundtrip a", 2026-12-13: roundtrip_ui's downloads go through curl.exe, not node
    "roundtrip: node opens no download socket of its own": ("tests/browser/roundtrip_ui.js",
        "const { requestTracker, settle } = require('./lib/stall_report');\n",
        "const { requestTracker, settle } = require('./lib/stall_report');\nconst http = require('http');\n",
        {"catcher": "tests/test_roundtrip_get.py::test_node_opens_no_socket_of_its_own"}),
    "roundtrip: curl's answer is read back whole": ("tests/browser/roundtrip_ui.js",
        "      try { buf = fs.readFileSync(file); }", "      try { buf = fs.readFileSync(file).subarray(1); }",
        {"catcher": "tests/test_roundtrip_get.py::test_its_get_brings_back_status_and_bytes_through_curl"}),
    # what Cloud Run installs is what the tests ran (manifold3d 4.0.0, the night of 2026-12-13)
    "deploy: manifold3d stays below 4": ("requirements.txt", "manifold3d>=3.0,<4\n", "manifold3d>=3.0\n",
        {"catcher": "tests/test_requirements.py::test_manifold3d_stays_below_4"}),
    # B1 of UXReview 2026-12-12 (the owner's "ux pulley rec", "b1 words ok, comma always decimal"):
    # cct_common 0.96.1's cct_numbers.js on every page with number fields
    "decimal comma: the page loads cct_numbers.js": ("templates/index.html",
        '<script src="/static/cct/cct_numbers.js"></script>\n', "",
        {"catcher": "tests/test_decimal_comma.py::test_every_page_with_number_fields_loads_cct_numbers"}),
    "decimal comma: the Onshape panel loads it": ("templates/onshape_panel.html",
        '<script src="/static/cct/cct_numbers.js"></script>', "",
        {"catcher": "tests/test_decimal_comma.py::test_every_page_with_number_fields_loads_cct_numbers"}),
    "decimal comma: an agent's 5,5 is 5.5": ("cct_common/agent_api.py",
        "        x = float(decimal_text(value))", "        x = float(str(value).replace(',', ''))",
        {"catcher": "tests/test_decimal_comma.py::test_an_agents_decimal_comma_is_a_point"}),
    # the owner's "pulley inch bore b", 2026-12-13: a bore being typed is not clamped
    "inch bore: the Bore being typed is not clamped": ("templates/index.html",
        "  if ((force || document.activeElement !== el) && !isNaN(v) && v < 1) {",
        "  if (!isNaN(v) && v < 1) {",
        {"catcher": "tests/test_inch_bore.py::test_a_bore_being_typed_is_not_clamped"}),
    # the owner's "pulley gate a", 2026-12-14: roundtrip_ui's import checks the file reached the page
    "roundtrip: the file is checked into the page's input": ("tests/browser/roundtrip_ui.js",
        "        inInput = (await js(\"document.getElementById('import-file-input').files.length\")) === 1;",
        "        inInput = true;",
        {"catcher": "tests/test_roundtrip_import.py::test_a_file_that_never_arrives_says_so"}),
    "roundtrip: a refused import says the page's words": ("tests/browser/roundtrip_ui.js",
        "      if (refusedImport) { rec.problems.push(`import ${ext}: the page says: ${refusedImport}`); continue; }",
        "      if (false) { rec.problems.push(`import ${ext}: the page says: ${refusedImport}`); continue; }",
        {"catcher": "tests/test_roundtrip_import.py::test_a_refused_import_says_the_pages_words"}),
    # cct_common 0.99.0: Orbitron 900 is the app's own, never Google's (campaign 2026-12-14-cct-common-0990-sync)
    "fonts: the page loads the app's own Orbitron": ("templates/index.html",
        '  <link rel="stylesheet" href="/static/cct/cct_fonts.css">\n', "\n",
        {"catcher": "tests/test_self_hosted_fonts.py::test_the_page_loads_the_apps_own_orbitron"}),
    "fonts: nothing is asked of Google Fonts": ("templates/index.html",
        '  <link rel="stylesheet" href="/static/cct/cct_fonts.css">\n',
        '  <link rel="stylesheet" href="/static/cct/cct_fonts.css">\n  <link rel="preconnect" href="https://fonts.gstatic.com">\n',
        {"catcher": "tests/test_self_hosted_fonts.py::test_the_page_asks_nothing_of_google_fonts"}),
    # the CCT formatting standard (cct_common 0.100.0; the owner's "pulley account a", 2026-12-14):
    # style.css restates no shared selector
    "css: style.css restates no shared selector": ("static/style.css",
        "/* ── Token account box and dialogs (static/cct/tokens.js) ── */\n",
        "/* ── Token account box and dialogs (static/cct/tokens.js) ── */\n.cct-account { margin-left: auto; }\n",
        {"catcher": "tests/test_shared_css_not_restated.py::test_the_apps_css_restates_no_shared_selector"}),
    # a hub screw count of inf or nan (Gear's report, 2026-12-16; the owner's "a")
    "screw count: set_screw takes inf as no screws": ("geometry/set_screw.py",
        "    if not math.isfinite(count) or int(count) <= 0:\n",
        "    if int(count) <= 0:\n",
        {"catcher": "tests/test_screw_count_refused.py::test_set_screw_parse_takes_a_count_past_float_range_as_no_screws"}),
    "screw count: the hub reader takes inf as none": (AP,
        "    screw_count  = min(2, max(0, int(count))) if math.isfinite(count) else 0\n",
        "    screw_count  = min(2, max(0, int(count)))\n",
        {"catcher": "tests/test_screw_count_refused.py::test_the_hub_reader_takes_0_to_2_screws"}),
    "screw count: the hub reader takes no more than 2": (AP,
        "    screw_count  = min(2, max(0, int(count))) if math.isfinite(count) else 0\n",
        "    screw_count  = max(0, int(count)) if math.isfinite(count) else 0\n",
        {"catcher": "tests/test_screw_count_refused.py::test_the_hub_reader_takes_0_to_2_screws"}),
    "settings: the 3D preview is checked": (AP,
        "_SETTINGS_CHECKED = ('/api/dimensions', '/api/preview-stl')\n",
        "_SETTINGS_CHECKED = ('/api/dimensions',)\n",
        {"catcher": "tests/test_screw_count_refused.py::test_the_3d_preview_names_the_setting"}),
    "settings: a STEP job's design is checked": (AP,
        "_JSON_SETTINGS_CHECKED = ('/api/download/step-async', '/api/download/all-step-async')\n",
        "_JSON_SETTINGS_CHECKED = ('/api/download/all-step-async',)\n",
        {"catcher": "tests/test_screw_count_refused.py::test_a_step_job_is_refused_before_it_starts"}),
    # the live-reload tag off Cloud Run only (CCT_WebSite's report, 2026-12-15; the owner's "a")
    "live reload: no script tag on Cloud Run": (AP,
        "    return {'live_reload': not os.environ.get('K_SERVICE')}\n",
        "    return {'live_reload': True}\n",
        {"catcher": "tests/test_api.py::test_the_page_asks_for_live_reload_on_the_dev_server_only"}),
}


if __name__ == "__main__":
    os.environ.setdefault("QUEUE_DISABLED", "1")                  # what the day runs and the nightly set
    os.environ.setdefault("SMALL_STEP_BIN", nightly_test.SMALL_STEP)
    sys.exit(controls.main(BREAKS, sys.argv[1:]))

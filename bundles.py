"""
bundles.py — the download window's zip (ADR-008): every file the customer
ticked, for every part shown, in one zip, charged once for the whole
design at the highest tier ticked.

    POST /api/download/bundle
        {"design_id": "...", "name": "HTD-5M-20T",
         "files": [{"path": "/download/step", "params": {...}}, ...],
         "_fpt": "..."}                       (tokens off: the weekly trial token)
        -> {"job_id", "status_url"}; the job's output_file is the zip.
    The zip is served from its results.py link (/download/result/...).

The route is cct_common's (cct_common.download_bundle, moved there with the
Download window; the 2026-10-01 UI audit, row 37); this app runs it as a job
on its queue, charged through charging.charges, the zip stored through
results.py (a random 192-bit link, deleted after an hour).
"""
from __future__ import annotations

from cct_common.download_bundle import MAX_FILES, register_bundle_routes as _register  # noqa: F401
from cct_common.download_bundle import _filename, safe_name as _safe_name  # noqa: F401

from charging import charges
from results import save_result

BUNDLE_ROUTE = "/api/download/bundle"


def refuse_bad_settings(app):
    """A zip whose design has a setting the page couldn't have sent is refused at once, with the
    400 the Dimensions panel and every /download/* route give (geometry/labels.check: the message,
    the field, the Auto-fix), before the route signs anyone in, charges, or starts a job. Before
    it, the job started and its first file failed with that refusal after the wait (a DXF of a
    drive past the 10000 mm centre distance, 2026-11-10; the owner's "pulley dxf a", 2026-12-12).
    A refusal isn't a failed download: no row for the admin page's Download failures tab, and
    the answer says one is handled, so the page doesn't report it either. An agent's short link
    holds parameters the agent API already checked: it is left to the route."""
    from flask import g, jsonify, request

    from cct_common.agent_links import PARAM
    from geometry import labels

    @app.before_request
    def _refuse_bad_bundle_settings():
        if request.method != "POST" or request.path != BUNDLE_ROUTE:
            return None
        body = request.get_json(silent=True)
        files = body.get("files") if isinstance(body, dict) else None
        for f in files if isinstance(files, list) else ():
            params = f.get("params") if isinstance(f, dict) else None
            if not isinstance(params, dict) or PARAM in params:
                continue
            try:
                labels.check({str(k): str(v) for k, v in params.items()})
            except labels.SettingError as e:
                # cct_common.download_failures keeps no row and marks the answer handled
                g.cct_download_failure_recorded = True
                return jsonify(error=str(e), field=e.field, fix=e.fix), 400
        return None


def register_bundle_routes(app, *, log_dir: str, record_trial, create_job, start_job,
                           update_progress, finish_job, run_inline, guard=lambda f: f):
    """record_trial(body) consumes the weekly-trial token when tokens are off;
    run_inline() says whether to run the job in the request (tests, desktop);
    guard wraps the start route (the app's queue-session check)."""
    refuse_bad_settings(app)
    _register(app, charges=charges, default_name="pulley",
              jobs=(create_job, start_job, update_progress, finish_job),
              save_result=lambda data, filename: save_result(log_dir, data, filename),
              record_trial=record_trial, run_inline=run_inline, guard=guard)

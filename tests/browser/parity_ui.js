// The page details that keep Timing Pulley Generator in line with Sprocket and
// Gear Designer (the 2026-10-01 UI audit), driven end to end in headless Chrome
// over CDP (same approach as help_ui.js — no Playwright):
//
//   * a first visit titles the left panel "Pulley 1" while Two Pulley Drive is on
//   * the line under the 2D preview is rebuilt on leaving 3D Mode, and names
//     pulley 1, pulley 2 and the drive
//   * unticking and re-ticking Two Pulley Drive keeps the centre distance
//   * the drive bar's right-hand group, and the mm / inch switch (cct_units.js)
//
// Needs a running app (tokens off is fine):
//   QUEUE_DISABLED=1 python app.py --port 5099 --no-debug
//   node tests/browser/parity_ui.js http://127.0.0.1:5099
const { spawn } = require('child_process');
const os = require('os');
const path = require('path');
const fs = require('fs');

const [BASE] = process.argv.slice(2);
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const { CHROME_FLAGS } = require('./lib/chrome_flags');
const { logTail, within } = require('./lib/stall_report');
const { pictureState, pictureFailure, pictureTracker, pictureReport } = require('./lib/stall_report');
// The msi night of 2026-12-17: this harness sat 30 minutes with no output until tools/harnesses.py
// stopped it (its usual time is under 70 s), so nothing said where it was. Now a Chrome call or page
// promise with no answer in CALL_MS fails, and the whole run stops at RUN_MS; either way it says the
// last check it reached and quotes the dev server's log (HARNESS_SERVER_LOG).
const CALL_MS = 60000;
const RUN_MS = 10 * 60000;
// WebGL in software (SwiftShader), not the GPU: msi's GPU, run over ssh at night, lost contexts
// until Chrome blocked WebGL for the page, failing whichever harness needed the 3D view next
// (undo_ui 10-28, bore_ui 10-29); the same runs here passed.
const SOFTWARE_GL = ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'];
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'cdp-parity-'));
const chrome = spawn(CHROME, [...CHROME_FLAGS, ...SOFTWARE_GL,
  `--user-data-dir=${profile}`, '--window-size=1500,1000',
  '--use-angle=swiftshader', '--enable-unsafe-swiftshader', 'about:blank']);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); };
const lastStep = () => (results.length ? `after "${results[results.length - 1].name}"` : 'before the first check');
const pictures = pictureTracker();
const serverLog = () => {
  const log = logTail(process.env.HARNESS_SERVER_LOG, 15);
  return (log.lines ? [`the dev server's log, last ${log.lines.length} lines (${log.file}):`, ...log.lines.map(l => '  ' + l)].join('\n')
                   : `the dev server's log: ${log.why}`) + `\n${pictureReport(pictures)}`;
};
// A harness that stops early fails as a check of its own, so the run's last line counts it.
const stopped = why => { console.error(why); check('the harness ran to its end', false, why.split('\n')[0]); finish([]); chrome.kill(); process.exit(1); };
const runLimit = setTimeout(() => stopped(`parity_ui stopped after ${RUN_MS / 60000} min, ${lastStep()}\n${serverLog()}`), RUN_MS);

async function main() {
  // Chrome picks a free port and writes it to DevToolsActivePort.
  let port = null;
  for (let i = 0; i < 100 && !port; i++) {
    try { port = Number(fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]); }
    catch (e) { await sleep(100); }
  }
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === 'page'); }
    catch (e) { await sleep(200); }
  }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r, j) => {   // a socket that never opens would end node silently, with no output
    ws.addEventListener('open', r);
    ws.addEventListener('error', () => j(new Error(`the CDP socket failed (${ws.url})`)));
  });
  let id = 0; const pending = new Map(); const errors = [];
  ws.addEventListener('message', ev => {
    const m = JSON.parse(ev.data);
    pictures.event(m);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error')
      errors.push(m.params.args.map(a => a.value ?? a.description).join(' '));
  });
  const send = (method, params = {}) => {
    const i = ++id;
    return within(new Promise(r => { pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); }), CALL_MS, () => {
      pending.delete(i);
      return `Chrome gave no answer in ${CALL_MS / 1000} s to ${method} ${JSON.stringify(params).slice(0, 160)}, ${lastStep()}\n${serverLog()}`;
    });
  };
  const js = async expr => {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.result.exceptionDetails) throw new Error(expr.slice(0, 80) + ' -> ' + (r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text));
    return r.result.result.value;
  };
  // Every page load waits for the page's own idle hook (index.html's pageIdle: the start-up,
  // its fetches and debounced redraws, the drawing overlay), or fails saying the page never
  // settled. A fixed sleep let Sprocket's harnesses go on mid-start-up (night of 2026-10-22).
  const settled = async (what, ms = 60000) => {
    const t = Date.now();
    while (Date.now() - t < ms) {
      if (await js("document.readyState === 'complete' && typeof pageIdle === 'function' && pageIdle()").catch(() => false)) return;
      await sleep(150);
    }
    const waits = await js("typeof pageWaits === 'function' ? pageWaits() : null").catch(() => null);
    throw new Error(`the page never settled in ${ms / 1000} s (${what}); it waits on ${JSON.stringify(waits)}`);
  };
  const waitFor = async (expr, ms = 15000) => {
    const t = Date.now();
    while (Date.now() - t < ms) { try { if (await js(expr)) return true; } catch (e) {} await sleep(150); }
    return false;
  };
  const text = elId => js(`document.getElementById('${elId}').textContent.trim()`);
  const val = elId => js(`document.getElementById('${elId}').value`);
  await send('Runtime.enable'); await send('Page.enable'); await send('Network.enable');
  await send('Page.navigate', { url: BASE + '/' });
  await settled(BASE + '/');

  // ── 0. Orbitron 900 from the app itself (cct_common 0.99.0's cct_fonts.css), never Google ──
  // fonts.check alone is true when no Orbitron face exists at all (a fallback needs no loading),
  // so the check is that this page's Orbitron 900 face loaded and the 3D MODE label uses it.
  const orbitron = await js(`document.fonts.load('900 1em Orbitron').then(() => ({
    loaded: [...document.fonts].some(f => f.family.replace(/["']/g, '') === 'Orbitron' && String(f.weight) === '900' && f.status === 'loaded'),
    check: document.fonts.check('900 1em Orbitron'),
    label: getComputedStyle(document.querySelector('.mode3d-text')).fontFamily,
    google: performance.getEntriesByType('resource').filter(e => /fonts\.(googleapis|gstatic)\.com/.test(e.name)).length }))`);
  check('fonts: Orbitron 900 loads from the app, and the 3D MODE label uses it',
        orbitron.loaded && orbitron.check && /Orbitron/.test(orbitron.label), orbitron);
  check('fonts: nothing asked of Google', orbitron.google === 0, orbitron);

  // ── 1. first visit: "Pulley 1" beside "Pulley 2" ────────────────────────────
  check('first visit: Two Pulley Drive is on', await js(`document.getElementById('dual_enable').checked`));
  const t1 = await text('panel1-title');
  check('first visit: left panel says "Pulley 1"', t1 === 'Pulley 1', t1);

  // ── 1b. 3D Mode (rows 13, 32–35) ────────────────────────────────────────────
  check('row 35: a fresh page greys the unticked Hub card',
        await js(`!document.getElementById('hub1_enabled').checked && document.getElementById('hub1-body').style.opacity === '0.45'`));
  await js(`(() => { const f = document.getElementById('feature_build'); f.checked = true; onFeatureBuildToggle(); })()`);
  await waitFor(`document.getElementById('preview-footer').textContent.includes('drag to orbit')`, 30000);
  await settled('3D Mode');
  check('row 13: Import stays in 3D Mode', await js(`document.getElementById('import_btn').offsetParent !== null`));
  const cards = await js(`[...document.querySelectorAll('#panel1 .card')].filter(c => c.offsetParent !== null)
    .map(c => (c.querySelector(':scope > h2, :scope > .hub-header') || c).textContent.replace(/[▲▼ⓘ]/g, '').replace(/\\s+/g, ' ').trim())`);
  check('row 33: 3D cards Hub → Spokes → Flanges → Download', JSON.stringify(cards) === JSON.stringify(['Hub', 'Spokes', 'Flanges', 'Download']), cards);
  check('row 32: the Drive / Pulley 1 / Pulley 2 picker', await js(`document.getElementById('view3d_which').offsetParent !== null`));
  const shown = () => js(`(() => { const v = []; threeScene.traverse(o => { if (o.isMesh && o.userData.part !== undefined && o.visible) v.push(o.userData.part); }); return v.sort().join(); })()`);
  check('Drive: both pulleys and the belt', (await shown()) === '1,2,belt', await shown());
  await js(`(() => { const s = document.getElementById('view3d_which'); s.value = '2'; s.dispatchEvent(new Event('change')); })()`);
  check('Pulley 2: just pulley 2', (await shown()) === '2', await shown());
  await js(`(() => { const s = document.getElementById('view3d_which'); s.value = '1'; s.dispatchEvent(new Event('change')); })()`);
  check('Pulley 1: just pulley 1', (await shown()) === '1', await shown());
  await js(`(() => { const s = document.getElementById('view3d_which'); s.value = 'drive'; s.dispatchEvent(new Event('change')); })()`);

  // The 3D view is cct_common's createViewer: a sideways drag orbits the part's axis, z,
  // so the camera keeps its height (the owner, 2026-10-29: "fix the drag"; this page's
  // own viewer orbited +y). Top looks straight down with +y up; the next view puts +z back.
  const camRel = () => js(`(() => { const p = threeCamera.position, t = threeControls.target;
    return [p.x - t.x, p.y - t.y, p.z - t.z, ...threeCamera.up.toArray()]; })()`);
  // The camera at rest: the same place 5 frames running (a drag's damping coasts on; a snap is
  // at once). Not page work, so not in settled().
  const camStill = async () => {
    let last = null, same = 0;
    for (let i = 0; i < 600 && same < 5; i++) {
      const now = JSON.stringify(await js(`new Promise(r => requestAnimationFrame(() => r((() => { const p = threeCamera.position;
        return [p.x, p.y, p.z].map(v => v.toFixed(6)); })())))`));
      same = now === last ? same + 1 : 0; last = now;
    }
    return same >= 5;
  };
  await js(`snapView('oblique')`); await camStill();
  const box = await js(`(() => { const r = document.getElementById('three-canvas').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  const before = await camRel();
  await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box[0], y: box[1] });
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: box[0], y: box[1], button: 'left', clickCount: 1 });
  for (let i = 1; i <= 10; i++) {
    await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box[0] + 15 * i, y: box[1], button: 'left', buttons: 1 });
    await sleep(30);
  }
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: box[0] + 150, y: box[1], button: 'left', clickCount: 1 });
  await camStill();
  const after = await camRel();
  check('3D: a sideways drag orbits z (the camera keeps its height)',
        Math.abs(after[2] - before[2]) < 1e-3 && Math.hypot(after[0] - before[0], after[1] - before[1]) > 1, { before, after });
  await js(`snapView('top')`); await camStill();
  const top = await camRel();
  check('3D: Top looks straight down, +y up', Math.hypot(top[0], top[1]) < 1e-3 && top[2] > 0 && top[4] === 1, top);
  await js(`snapView('front')`); await camStill();
  check('3D: the next view puts +z back up', (await camRel()).slice(3).join() === '0,0,1', await camRel());
  await js(`(() => { const f = document.getElementById('feature_build'); f.checked = false; onFeatureBuildToggle(); })()`);
  await settled('2D');

  // ── 2. the status line names both pulleys and the drive ─────────────────────
  const line2d = await text('preview-footer');
  check('status line: pulley 1, pulley 2, belt, centre',
        /P1: \d+T/.test(line2d) && /P2: \d+T/.test(line2d) && /-tooth belt/.test(line2d) && / C [\d.]+ mm/.test(line2d), line2d);

  // ── 3. leaving 3D Mode puts the 2D status line back ─────────────────────────
  await js(`(() => { const f = document.getElementById('feature_build'); f.checked = true; onFeatureBuildToggle(); })()`);
  check('3D Mode: the 3D view writes its own line',
        await waitFor(`document.getElementById('preview-footer').textContent.includes('drag to orbit')`, 30000),
        await text('preview-footer'));
  await js(`(() => { const f = document.getElementById('feature_build'); f.checked = false; onFeatureBuildToggle(); })()`);
  await settled('leaving 3D Mode');
  const back = await text('preview-footer');
  check('leaving 3D Mode: the 2D line is back', !back.includes('3D') && !back.includes('orbit') && /P1: \d+T/.test(back), back);

  // ── 4. re-ticking Two Pulley Drive keeps the centre distance ────────────────
  await js(`(async () => { document.getElementById('center_distance').value = 120; await correctCenterDistance(); })()`);
  await settled('the centre');
  const c0 = parseFloat(await val('center_distance'));
  check('a centre distance near 120 mm is set', Math.abs(c0 - 120) < 3, c0);
  await js(`(() => { const d = document.getElementById('dual_enable'); d.checked = false; onDualToggle(); })()`);
  await settled('one pulley');
  check('one pulley: left panel says "Pulley"', (await text('panel1-title')) === 'Pulley');
  await js(`(() => { const d = document.getElementById('dual_enable'); d.checked = true; onDualToggle(); })()`);
  await settled('two pulleys');
  const c1 = parseFloat(await val('center_distance'));
  check('re-ticked: the centre distance is kept', Math.abs(c1 - c0) < 0.01, { before: c0, after: c1 });
  check('re-ticked: left panel says "Pulley 1"', (await text('panel1-title')) === 'Pulley 1');

  // ── 4b. a download asked for right after typing is of the settled drive (2026-12-23) ──
  // A typed centre or belt waits 3 s for its fix; opening the Download window runs it now.
  const typed = (elId, v) => js(`(() => { const e = document.getElementById('${elId}'); e.value = '${v}';
    e.dispatchEvent(new Event('input', { bubbles: true })); return new Promise(r => setTimeout(r, 200)); })()`);
  const asked = async () => {
    const t = Date.now();
    await js('openDownloadWindow()');
    const p = await js(`(() => { const p = _dlFiles('belt', 'dxf')[0].params; return { c: p.center_distance, n: String(p.n_belt), d: JSON.parse(p.design).center_distance }; })()`);
    p.ms = Date.now() - t;
    await waitFor(`!!document.querySelector('.cct-dl')`);
    await js(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))`);
    return p;
  };
  const beltOf = q => js(`fetch('/api/belt?family=' + document.getElementById('family').value + '&pitch=' + document.getElementById('pitch').value
    + '&teeth1=' + document.getElementById('teeth').value + '&teeth2=' + document.getElementById('p2_teeth').value + '&${q}').then(r => r.json())`);
  await typed('center_distance', '137');
  const byCentre = await asked(), wantC = await beltOf('mode=from_center&center_distance=137');
  check('typed centre: the download asks for the settled one, at once',
        byCentre.c === wantC.center_dist_mm.toFixed(2) && byCentre.d === byCentre.c && byCentre.n === String(wantC.n_belt) && byCentre.ms < 2500, { byCentre, wantC });
  await settled('the typed centre');
  await typed('belt_teeth', String(wantC.n_belt + 9));
  const byBelt = await asked(), wantB = await beltOf(`mode=from_teeth&n_belt=${wantC.n_belt + 9}`);
  check('typed belt teeth: the download asks for that belt at its own centre, at once',
        byBelt.c === wantB.center_dist_mm.toFixed(2) && byBelt.n === String(wantB.n_belt) && byBelt.ms < 2500, { byBelt, wantB });
  await settled('the typed belt');

  // ── 5. the drive bar: units · Import · this app's help · ⓘ (rows 9–13) ────
  const right = () => js(`[...document.querySelector('.drive-bar-right').children]
    .filter(e => e.offsetParent !== null).map(e => e.id || e.className.split(' ')[0]).join()`);
  check('drive bar right, 2D: units, Import, Laser/Waterjet, ⓘ',
        (await right()) === 'drive-units,import_btn,drive-info-btn,btn-help', await right());
  check("Import's icon is 📂", await js(`document.getElementById('import_btn').textContent.startsWith('\u{1F4C2}')`));

  // ── 6. the mm / inch switch (row 10, cct_common's cct_units.js) ─────────────
  const nativeText = elId => js(`Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').get.call(document.getElementById('${elId}'))`);
  const typeIn = (elId, s) => js(`(() => { const el = document.getElementById('${elId}');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, '${s}');
    el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  const bound = await js(`[...document.querySelectorAll('label')].filter(l => /\\(mm/.test(l.textContent) && !l.querySelector('.unit-label')).map(l => l.textContent.trim())`);
  check('every "(mm)" label carries the unit label', bound.length === 0, bound);
  const nBound = await js(`[...document.querySelectorAll('input')].filter(i => i._cctUnits).length`);
  check('the length fields are bound', nBound > 30, nBound);
  await js(`document.getElementById('bore').value = 8`);
  const undoBefore = await js(`document.getElementById('undo_btn').disabled`);
  await js(`(() => { const u = document.getElementById('units'); u.value = 'in'; u.dispatchEvent(new Event('change')); })()`);
  await settled('inch');
  check('inch: Bore shows 0.3150 in', (await nativeText('bore')) === '0.3150', await nativeText('bore'));
  check('inch: the script still reads 8 mm', (await val('bore')) === '8', await val('bore'));
  check('inch: the labels say in', await js(`document.querySelector('label[for="bore"] .unit-label').textContent === 'in'`));
  check('inch: the status line is in inches', / in · PD [\d.]+ in/.test(await text('preview-footer')), await text('preview-footer'));
  check('inch: Pitch diameter in inches', /in$/.test(await text('pitch-circle-info')), await text('pitch-circle-info'));
  check('the switch is not an undo step', (await js(`document.getElementById('undo_btn').disabled`)) === undoBefore);
  await typeIn('bore', '0.5');
  await settled('0.5 in');
  check('typed 0.5 in: the design gets 12.7 mm', (await val('bore')) === '12.7' && (await js(`collectSettings().bore`)) === '12.7', await val('bore'));
  await js('window.__beforeReload = true');
  await send('Page.reload');
  await waitFor('!window.__beforeReload && document.readyState === "complete"', 30000);   // the new page, not the old
  await settled('reload');
  check('reload: still inch', (await val('units')) === 'in');
  check('reload: Bore shows 0.5000 in, is 12.7 mm', (await nativeText('bore')) === '0.5000' && (await val('bore')) === '12.7',
        [await nativeText('bore'), await val('bore')]);
  await js(`(() => { const u = document.getElementById('units'); u.value = 'mm'; u.dispatchEvent(new Event('change')); })()`);
  await settled('mm');
  check('back to mm: Bore shows 12.7', (await nativeText('bore')) === '12.7', await nativeText('bore'));

  // ── 7. panels and preview, as Sprocket and Gear Designer (rows 19, 22, 25–30) ──
  check('row 19: Num. Teeth and Outer Dia. side by side, labels above',
        await js(`!!document.getElementById('teeth').closest('.size-row') && !!document.getElementById('od').closest('.size-row')`));
  const lock = await js(`document.getElementById('belt-lock-info').textContent.replace(/\\s+/g, ' ').trim()`);
  check('row 22: "Belt: …" over "Locked to Pulley 1"', /^Belt: \S.* Locked to Pulley 1$/.test(lock), lock);
  const tabs = await js(`[...document.querySelectorAll('button.preview-tab')].filter(b => b.offsetParent !== null).map(b => b.id).join()`);
  check('row 25: one Belt toggle, no 2D tab', tabs === 'tab-belt', tabs);
  await js(`document.getElementById('tab-belt').click()`);
  await settled('the belt view');
  check('row 25: Belt toggles the belt view on', await js(`previewTab === 'belt' && document.getElementById('tab-belt').classList.contains('active')`));
  await js(`document.getElementById('tab-belt').click()`);
  await settled('the belt view');
  check('…and off again, back to the pulleys', await js(`previewTab === 'pulley'`));
  check('row 26: no OD readout', !(await js(`!!document.getElementById('od-label')`)));
  // Row 27: the drive preview (a PNG): pulley 1 light blue, pulley 2 light red.
  const drawn = await js(pictureState('preview-img'));
  if (!drawn.ok) console.error(`${pictureFailure(drawn.src)}\n${pictureReport(pictures)}`);
  const tints = drawn.ok && await js(`(() => { const im = document.getElementById('preview-img');
      const c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
      const g = c.getContext('2d'); g.drawImage(im, 0, 0); const d = g.getImageData(0, 0, c.width, c.height).data;
      let blue = 0, red = 0;
      for (let i = 0; i < d.length; i += 16) {
        if (Math.abs(d[i] - 214) < 4 && Math.abs(d[i + 1] - 232) < 4 && Math.abs(d[i + 2] - 245) < 4) blue++;
        if (Math.abs(d[i] - 243) < 4 && Math.abs(d[i + 1] - 211) < 4 && Math.abs(d[i + 2] - 207) < 4) red++;
      }
      return { blue, red }; })()`);
  check('row 27: pulley 1 light blue, pulley 2 light red', drawn.ok && tints.blue > 100 && tints.red > 100,
        drawn.ok ? tints : pictureFailure(drawn.src));
  // A picture whose connection is cut is told at once, by its address, with the browser's error; then a good one is in again.
  await send('Network.setBlockedURLs', { urls: ['*/api/preview?*'] });
  await js('updatePreview()');
  const cut = await js(pictureState('preview-img'));
  await settled('the cut picture');
  const told = pictureReport(pictures);
  await send('Network.setBlockedURLs', { urls: [] });
  check('a picture that fails is told at once', !cut.ok && /\/api\/preview\?/.test(cut.src) && /FAILED .*\(inspector\)/.test(told), { cut, told });
  await js('updatePreview()');
  await settled('the picture drawn again');
  check('…and the next one is drawn', (await js(pictureState('preview-img'))).ok);
  const dims = await js(`(() => { const s = document.querySelector('#dims-details > summary'); const cs = getComputedStyle(s);
    return { upper: cs.textTransform, colour: cs.color }; })()`);
  check('row 30: Dimensions heading as the cards\'', dims.upper === 'uppercase' && dims.colour === 'rgb(0, 120, 212)', dims);

  // ── 8. the CCT formatting standard (cct_common 0.100.0's format_check.js), on the desktop
  // and at a 390 px phone. An allow names a known item, not a whole id: any other finding under
  // an allowed id still fails.
  const { formatCheck, formatLines } = require('../../cct_common/testing/format_check.js');
  const KNOWN = {   // id -> [what it allows, the items' words]; campaign 2026-12-15-formatting-standard-0100-sync
    labels: ['Family and Pitch labels sit beside their boxes: .cct-pair waits on the owner\'s before/after',
             [/^label\.has-picture "Family" for select#family /, /^label\.has-picture "Pitch" for select#pitch /]],
    titlebar: ['the title bar on a phone: known at 0.100.0, not yet fixed', [/^the title bar is [\d.]+ px high, not 54 ± 2$/]],
  };
  const fmt = async (where, ids, phone) => {
    const allow = Object.fromEntries(ids.map(id => [id, KNOWN[id][0]]));
    const res = await formatCheck({ evaluate: expr => js(expr) }, { allow, phone });
    for (const line of formatLines(res)) console.log(`  [${where}]${line}`);
    const unknown = res.allowed.filter(f => !KNOWN[f.id][1].some(re => re.test(f.what)));
    check(`format (${where}): the page follows the CCT formatting standard`, res.findings.length === 0, res.findings);
    check(`format (${where}): what it allows is only the known items`, unknown.length === 0, unknown);
  };
  await fmt('desktop', ['labels'], false);
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await send('Page.navigate', { url: BASE + '/' });
  await settled('the page at 390 px');
  await fmt('phone', ['labels', 'titlebar'], true);
  // The page as wide as the phone, in both modes, and the Download window whole on it (12-26: the Centre Distance
  // and Belt Height rows and the title bar made it 678 px, and the window opened half off the screen).
  for (const on of [false, true]) for (const width of [390, 360]) {
    await send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 2, mobile: true });
    await js(`(() => { const c = document.getElementById('feature_build'); if (c.checked !== ${on}) c.click(); })()`);
    await settled(`the phone page, 3D ${on}`);
    const where = `${width} px phone, 3D Mode ${on ? 'on' : 'off'}`;
    check(`${where}: the page is as wide as the screen`,
          await waitFor(`document.documentElement.scrollWidth === ${width} && document.body.classList.contains('feature-build') === ${on}`, 5000),
          await js('document.documentElement.scrollWidth'));
    await js('openDownloadWindow()');
    await waitFor("document.querySelector('.cct-dialog')?.getBoundingClientRect().width > 0");
    const win = await js(`(() => { const r = document.querySelector('.cct-dialog').getBoundingClientRect();
      return { left: r.left, top: r.top, right: r.right, bottom: r.bottom }; })()`);
    check(`${where}: the Download window is whole`, win.left >= 0 && win.top >= 0 && win.right <= width && win.bottom <= 844, win);
    await js("[...document.querySelectorAll('.cct-dialog button')].find(b => b.textContent.trim() === 'Cancel').click()");
    await waitFor("!document.querySelector('.cct-dialog')");
  }
  await send('Emulation.clearDeviceMetricsOverride');

  check('no page errors', errors.length === 0, errors);
  finish(errors);
  ws.close(); chrome.kill();
}

function finish(errors) {
  clearTimeout(runLimit);
  for (const r of results) console.log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.ok ? '' : '  -> ' + String(JSON.stringify(r.detail)).slice(0, 400)}`);
  console.log(`page errors: ${errors.length ? JSON.stringify(errors.slice(0, 5)) : 'none'}`);
  const failed = results.filter(r => !r.ok).length;
  console.log(`${results.length - failed}/${results.length} passed`);
  process.exitCode = failed ? 1 : 0;
}
main().catch(e => stopped(String(e && e.stack || e)));

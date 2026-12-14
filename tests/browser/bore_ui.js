// Drives Bore Shape (the Sprocket app's) in the Size card over CDP: Round /
// D-flat / Keyway / Spline, the ISO 14 presets and ISO 4156 modules, the
// bore a spline sets and locks, what the page sends, the Dimensions rows,
// saving and reloading, links old (a D-flat on the hub) and new (a spline),
// and a design saved before Bore Shape (D-Shaft in Retention) moving over.
// ADR-017: the bore is the hole at the default fit (from /api/spline), the
// retaining ring and splined washer, Retention locked to None, and the
// sample shaft and washer in the download window.
//
// Needs a running app (tokens off is fine):
//   QUEUE_DISABLED=1 python app.py --port 5197 --no-debug
//   node tests/browser/bore_ui.js http://127.0.0.1:5197
const { spawn } = require('child_process');
const os = require('os');
const path = require('path');
const fs = require('fs');

const [BASE] = process.argv.slice(2);
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const { CHROME_FLAGS } = require('./lib/chrome_flags');
// WebGL in software (SwiftShader), not the GPU: msi's GPU, run over ssh at night, lost contexts
// until Chrome blocked WebGL for the page, failing whichever harness needed the 3D view next
// (undo_ui 10-28, bore_ui 10-29); the same runs here passed.
const SOFTWARE_GL = ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'];
// Chrome picks a free debug port and writes it to DevToolsActivePort: harnesses run side by side
const devPort = () => { try { return Number(fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]); } catch (e) { return 0; } };
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'cdp-bore-'));
const chrome = spawn(CHROME, [...CHROME_FLAGS, ...SOFTWARE_GL,
  `--user-data-dir=${profile}`, '--window-size=1400,1000', 'about:blank']);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); };

async function main() {
  let target;
  for (let i = 0; i < 50 && !target; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${devPort()}/json/list`)).json()).find(t => t.type === 'page'); }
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
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error')
      errors.push(m.params.args.map(a => a.value ?? a.description).join(' '));
  });
  const send = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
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
  const waitFor = async (expr, ms = 10000) => {
    const t = Date.now();
    while (Date.now() - t < ms) { try { if (await js(expr)) return true; } catch (e) {} await sleep(150); }
    return false;
  };
  const load = async url => {
    await send('Page.navigate', { url });
    await settled(url);
  };
  const setSel = (sel, v) => js(`(() => { const e = document.querySelector('${sel}'); e.value = ${JSON.stringify(v)};
    e.dispatchEvent(new Event('change', {bubbles:true})); e.dispatchEvent(new Event('input', {bubbles:true})); })()`);
  const val = sel => js(`document.querySelector('${sel}').value`);
  const params = () => js('buildParams()');
  const shown = sel => js(`!document.querySelector('${sel}').classList.contains('hidden')`);
  const settle = () => settled('the spline');      // /api/spline's ask is page work (later), then its fetch
  const text = sel => js(`document.querySelector('${sel}').textContent`);

  await send('Runtime.enable'); await send('Page.enable');
  await load(BASE + '/');
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=12');
  await js("(() => { const d = document.getElementById('dual_enable'); if (d.checked) d.click(); })()");
  await settled('one pulley');

  // ── the menu ──
  check('Bore Shape: Round, D-flat, Keyway, Spline',
    JSON.stringify(await js("[...document.querySelectorAll('#bore1_shape option')].map(o => o.value)")) === '["round","flat","key","spline"]');
  check('round by default, nothing extra sent', (await val('#bore1_shape')) === 'round'
    && !('bore_shape' in await params()) && !('hub_flat_depth' in await params()));
  await setSel('#bore1_shape', 'flat');
  check('D-flat shows its depth and sends it', await shown('#bore1_flat_fields') && (await params()).hub_flat_depth === 0.5);
  await setSel('#bore1_shape', 'key');
  let p = await params();
  check('Keyway shows W and depth and sends them', await shown('#bore1_key_fields') && p.hub_keyway_w === 4 && p.hub_keyway_h === 2, p);

  // ── straight-sided splines ──
  await setSel('#bore1_shape', 'spline');
  // a spline or hex bore's top ring starts off, as in the connector (the owner's "ring default off",
  // 2026-12-04); ticked here for the ring checks below
  check('the top ring starts off', !(await js("document.getElementById('spline1_ring_top').checked"))
    && !(await js("document.getElementById('spline1_ring_bottom').checked")));
  await js("document.getElementById('spline1_ring_top').click()");
  const presets =await js("[...document.querySelectorAll('#spline1_preset option')].map(o => o.value)");
  check('ISO 14 presets: Custom, 15 light and 20 medium', presets.length === 36 && presets.includes('6,23,26,6'), presets.length);
  await setSel('#spline1_preset', '8,32,38,6');
  await settle();
  check('a preset fills N × d × D × B',
    [await val('#spline1_n'), await val('#spline1_minor'), await val('#spline1_major'), await val('#spline1_width')].join() === '8,32,38,6');
  check('the bore is the hole\'s minor at the default fit (H7 middle), and locked',
    (await val('#bore')) === '32.0125' && await js("document.getElementById('bore').disabled"), await val('#bore'));
  check('…the fit and the sample shaft shown', (await text('#spline1_info')).includes('ISO 14:1982 Table 2')
    && (await text('#spline1_info')).includes('sample shaft'), await text('#spline1_info'));
  check('…with a note saying so', await shown('#bore1_note') && (await js("document.getElementById('bore1_note').textContent")).includes('minor diameter'));
  p = await params();
  check('sends bore_shape=spline and its sizes', p.bore_shape === 'spline' && p.spline_type === 'straight'
    && p.spline_n === '8' && p.spline_major === '38' && !('hub_keyway_w' in p), p);
  await setSel('#spline1_width', '7');
  check('a typed size shows Custom', (await val('#spline1_preset')) === '');
  await setSel('#spline1_width', '6');
  check('…and the matching preset again', (await val('#spline1_preset')) === '8,32,38,6');

  // ── involute splines ──
  await setSel('#spline1_type', 'involute');
  check('Involute shows its fields', await shown('#spline1_involute') && !(await shown('#spline1_straight')));
  await setSel('#spline1_pa', '45');
  const mods45 = await js("[...document.querySelectorAll('#spline1_m option')].map(o => o.value)");
  check('45°: ISO 4156 modules 0.25 to 2.5', mods45[0] === '0.25' && mods45[mods45.length - 1] === '2.5', mods45);
  check('45°: fillet root only', await js("document.getElementById('spline1_root').disabled") && (await val('#spline1_root')) === 'fillet');
  await setSel('#spline1_pa', '30'); await setSel('#spline1_m', '1.5'); await setSel('#spline1_z', '20');
  await setSel('#spline1_root', 'flat');
  await settle();
  check('30° flat root, m 1.5 × 20: bore = ISO 4156\'s minor, 28.6718', (await val('#bore')) === '28.6718', await val('#bore'));
  p = await params();
  check('sends the involute', p.spline_type === 'involute' && p.spline_m === '1.5' && p.spline_z === '20' && p.spline_pa === '30', p);

  // ── the server draws it; the Dimensions panel shows it ──
  const status = await js(`fetch('/api/preview?' + new URLSearchParams(buildParams())).then(r => r.status)`);
  check('the 2D preview draws the spline', status === 200, status);
  await js("document.getElementById('dims-details').open = true");
  await waitFor("[...document.querySelectorAll('#dims-table tr')].some(r => r.textContent.startsWith('Spline major'))", 6000);
  const rows = await js("[...document.querySelectorAll('#dims-table tr')].map(r => r.textContent)");
  check('Dimensions: spline minor and major', rows.some(r => r.startsWith('Spline minor') && r.includes('28.67 mm'))
    && rows.some(r => r.startsWith('Spline major') && r.includes('32.25 mm')), rows);   // m(z + 1.5), flat root
  check('Dimensions: the sample shaft, ring and counterbore', rows.some(r => r.startsWith('Sample shaft major'))
    && rows.some(r => r.startsWith('Retaining ring') && r.includes('DIN 471'))
    && rows.some(r => r.startsWith('Ring counterbore diameter')), rows);

  // ── the retaining ring and washer; Retention ──
  p = await params();
  check('the ring on the top face once ticked, no washer',p.spline_ring_top === '1' && p.spline_ring_bottom === '0'
    && !('spline_washer' in p), p);
  check('…named, with its counterbore', (await text('#spline1_ring_info')).includes('DIN 471')
    && (await text('#spline1_ring_info')).includes('counterbore'),
    await text('#spline1_ring_info'));
  await js("document.getElementById('spline1_washer').click()");
  await settle();
  p = await params();
  check('the washer is sent and shown', p.spline_washer === '1' && (await text('#spline1_ring_info')).includes('washer'), p);
  check('Retention is None and locked, with a note', (await val('#hub1_retention')) === 'none'
    && await js("document.getElementById('hub1_retention').disabled") && await shown('#hub1_spline_note'));
  check('no screw is sent', !('hub_screw_size' in p) && !('hub_screw_count' in p), p);
  const parts = await js('_dlParts(true).map(x => x.id)');
  check('download window: the sample shaft and the washer', parts.includes('sh1') && parts.includes('wa1'), parts);
  const files = await js("_dlFiles('sh1', 'stl').concat(_dlFiles('wa1', 'dxf'), _dlFiles('sh1', 'step'))");
  // STEP: the shaft goes into the one assembly file, as every part's (2026-10-06, small_step assemble)
  check('…their routes; the shaft\'s STEP in the assembly', files.length === 3
    && files[0].path === '/download/spline-stl' && files[0].params.part === 'shaft'
    && files[1].path === '/download/spline-dxf' && files[1].params.part === 'washer'
    && files[2].path === '/download/assembly-step' && files[2].params.parts === 'sh1',
    files.map(f => [f.path, f.params.part || f.params.parts]));
  const shaft = await js(`fetch('/download/spline-stl?' + new URLSearchParams(_dlFiles('sh1', 'stl')[0].params)).then(r => r.status)`);
  check('…and the shaft downloads', shaft === 200, shaft);
  const tick = id => js(`document.getElementById('${id}').click()`);
  await tick('spline1_ring_top');                                          // off: no ring at all
  check('no ring: the washer box is off, and no washer part', await js("document.getElementById('spline1_washer').disabled")
    && !(await js('_dlParts(true).map(x => x.id)')).includes('wa1'));
  await tick('spline1_ring_top'); await tick('spline1_ring_bottom');       // both faces
  await settle();
  p = await params();
  check('rings on both faces', p.spline_ring_top === '1' && p.spline_ring_bottom === '1'
    && (await text('#spline1_ring_info')).includes('2 ×') && (await text('#spline1_ring_info')).includes('each face'),
    await text('#spline1_ring_info'));
  await tick('spline1_ring_top');                                          // the bottom only
  await settle();
  check('bottom face', (await params()).spline_ring_top === '0' && (await text('#spline1_ring_info')).includes('bottom face'));
  // "Make counterbore": under a ticked ring only, on by default, optional
  const cbShown = f => js(`!document.getElementById('spline1_cb_${f}').parentElement.classList.contains('hidden')`);
  check('Make counterbore shows under the ticked ring only', await cbShown('bottom') && !(await cbShown('top'))
    && await js("document.getElementById('spline1_cb_bottom').checked"));
  await tick('spline1_cb_bottom');
  await settle();
  p = await params();
  check('no counterbore: sent, and the ring sits on the face', p.spline_cb_bottom === '0' && !('spline_cb_top' in p)
    && (await text('#spline1_ring_info')).includes('no counterbore') && !(await text('#spline1_ring_info')).includes('counterbore Ø'),
    [p, await text('#spline1_ring_info')]);

  // ── saved and restored ──
  await js('saveSettings()');
  await load(BASE + '/');
  await settle();
  check('reload keeps the involute spline', (await val('#bore1_shape')) === 'spline' && (await val('#spline1_type')) === 'involute'
    && (await val('#spline1_m')) === '1.5' && (await val('#bore')) === '28.6718', [await val('#bore1_shape'), await val('#spline1_m'), await val('#bore')]);
  check('…and its ring and washer', !(await js("document.getElementById('spline1_ring_top').checked"))
    && await js("document.getElementById('spline1_ring_bottom').checked")
    && await js("document.getElementById('spline1_washer').checked") && (await val('#hub1_retention')) === 'none');
  check('…and no counterbore on that face', !(await js("document.getElementById('spline1_cb_bottom').checked")));
  await setSel('#bore1_shape', 'round');
  check('back to Round: the bore can be typed again', !(await js("document.getElementById('bore').disabled")) && !(await shown('#bore1_note')));
  check('…and Retention is free again', !(await js("document.getElementById('hub1_retention').disabled")) && !(await shown('#hub1_spline_note')));

  // ── links ──
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=10&hub_od=30&hub_height=12&hub_flat_depth=1.2&hub_screw_size=M4&hub_screw_count=1&hub_captured_nut=1');
  check('old link (D-flat on the hub): Bore Shape D-flat', (await val('#bore1_shape')) === 'flat' && (await val('#hub1_flat_depth')) === '1.2');
  check('…and its screw in Retention', (await val('#hub1_retention')) === 'set_screw_nut' && (await val('#hub1_screw_size')) === 'M4');
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=8&bore_shape=spline&spline_type=straight&spline_n=6&spline_minor=26&spline_major=30&spline_width=6&spline_ring=bottom&spline_washer=1');
  await settle();
  check('new link: the spline and its bore', (await val('#bore1_shape')) === 'spline' && (await val('#spline1_minor')) === '26'
    && (await val('#bore')) === '26.0105' && (await val('#spline1_preset')) === '6,26,30,6', await val('#bore'));
  check('…an older link\'s single ring (spline_ring=bottom) and washer', !(await js("document.getElementById('spline1_ring_top').checked"))
    && await js("document.getElementById('spline1_ring_bottom').checked") && await js("document.getElementById('spline1_washer').checked"));
  check('…with its counterbore (links from before the choice had one)', await js("document.getElementById('spline1_cb_bottom').checked"));
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=8&bore_shape=spline&spline_type=straight&spline_n=6&spline_minor=26&spline_major=30&spline_width=6&spline_ring_top=1&spline_ring_bottom=1&spline_cb_top=0');
  await settle();
  check('a link without the top counterbore', !(await js("document.getElementById('spline1_cb_top').checked"))
    && await js("document.getElementById('spline1_cb_bottom').checked") && (await params()).spline_cb_top === '0');

  // ── a design saved before Bore Shape ──
  await js(`localStorage.setItem('pulley_last', JSON.stringify(Object.assign(JSON.parse(localStorage.getItem('pulley_last') || '{}'),
    { family: 'HTD', pitch: '5M', teeth: '40', bore: '12', hub1_retention: 'd_shaft', hub1_flat_depth: '0.8',
      hub1_dshaft_screw: true, hub1_dshaft_screw_type: 'set_screw_insert', hub1_dshaft_screw_size: 'M3',
      bore1_shape: undefined })))`);
  await js(`(() => { const s = JSON.parse(localStorage.getItem('pulley_last')); delete s.bore1_shape;
    localStorage.setItem('pulley_last', JSON.stringify(s)); })()`);
  await load(BASE + '/');
  check('old saved D-Shaft retention: Bore Shape D-flat', (await val('#bore1_shape')) === 'flat' && (await val('#hub1_flat_depth')) === '0.8',
        [await val('#bore1_shape'), await val('#hub1_flat_depth')]);
  check('…its screw becomes the Retention', (await val('#hub1_retention')) === 'set_screw_insert' && (await val('#hub1_screw_size')) === 'M3',
        [await val('#hub1_retention'), await val('#hub1_screw_size')]);

  // ── Pulley 2 has its own ──
  await js("(() => { const d = document.getElementById('dual_enable'); if (!d.checked) d.click(); })()");
  await settled('two pulleys');
  await setSel('#bore2_shape', 'spline');
  await settle();
  p = await params();
  check('Pulley 2: its own spline, prefixed', p.p2_bore_shape === 'spline' && p.p2_spline_type === 'straight'
    && p.p2_spline_ring_top === '0' && (await val('#p2_bore')) === '23.0105', [p, await val('#p2_bore')]);   // its ring starts off too
  check('Pulley 2: its own sample shaft', (await js('_dlParts(true).map(x => x.id)')).includes('sh2'));

  // ── Auto-fix: a spline the part can't hold (bug report 2026-09-29) ──
  const fixBtn = "!!document.querySelector('#dims-fixes:not(.hidden) #dims_fix')";   // cct_autofix.js's (a)
  await js("localStorage.clear()");
  await load(BASE + '/?family=STD&pitch=8M&teeth=22&bore=8&bore_shape=spline&spline_type=straight&spline_n=6&spline_minor=23&spline_major=26&spline_width=6&spline_ring=top&hub_od=25&hub_height=10');
  await js("(() => { const d = document.getElementById('dual_enable'); if (d.checked) d.click(); const f = document.getElementById('feature_build'); if (!f.checked) f.click(); const h = document.getElementById('hub1_enabled'); if (!h.checked) h.click(); })()");
  await settle();
  check('the Hub card names the counterbore', (await text('#hub1_info')).includes('counterbore'), await text('#hub1_info'));
  check('Auto-fix is offered', await waitFor(fixBtn, 8000));
  await js("document.getElementById('dims_fix').click()");
  await settle();
  check('…and grows the hub round the ring', (await val('#hub1_od')) === '37.5', await val('#hub1_od'));
  check('…which clears the Hub card', !(await text('#hub1_info')).includes('⚠'), await text('#hub1_info'));
  await load(BASE + '/?family=HTD&pitch=5M&teeth=24&bore=8&bore_shape=spline&spline_type=straight&spline_n=6&spline_minor=23&spline_major=26&spline_width=6&spline_ring=top&hub_od=25&hub_height=10');
  await settle();
  check('a pulley too small for the spline: Auto-fix offered', await waitFor(fixBtn, 8000));
  await js("document.getElementById('dims_fix').click()");
  await settle();
  check('…picks the largest ISO 14 size that fits, and the hub for it',
    (await val('#spline1_preset')) === '6,16,20,4' && (await val('#spline1_minor')) === '16' && (await val('#hub1_od')) === '30.5',
    [await val('#spline1_preset'), await val('#hub1_od')]);
  // the bore is /api/spline's hole for the new size, after the settle on a busy machine
  check('…and the bore follows', await waitFor("document.getElementById('bore').value.startsWith('16.0')", 8000),
        await val('#bore'));

  // ── hex bar (ADR-018) ──
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=8');
  await js("(() => { const d = document.getElementById('dual_enable'); if (d.checked) d.click(); const f = document.getElementById('feature_build'); if (f.checked) f.click(); })()");
  await setSel('#bore1_shape', 'spline');
  await js("document.getElementById('spline1_ring_top').click()");        // off by default: the ring checks below
  await setSel('#spline1_type', 'hex');
  check('Hex bar shows its fields', await shown('#spline1_hex') && !(await shown('#spline1_straight')) && !(await shown('#spline1_involute')));
  const hexOpts = await js("[...document.querySelectorAll('#spline1_hex_preset option')].map(o => o.value)");
  check('hex stock: metric, inch and rounded', hexOpts.includes('metric:17') && hexOpts.includes('inch:12.7')
    && hexOpts.includes('inch:12.7:13.75'), hexOpts);
  await setSel('#spline1_hex_preset', 'inch:12.7');
  await settle();
  p = await params();
  check('1/2" hex: sent, and the bore is H11 across flats', p.spline_type === 'hex' && p.spline_af === '12.7'
    && p.spline_series === 'inch' && !('spline_rounded' in p) && (await val('#bore')) === '12.755', [p, await val('#bore')]);
  check('…its ring is SH-50', (await text('#spline1_ring_info')).includes('SH-50')
    && !(await text('#spline1_ring_info')).includes('McMaster'), await text('#spline1_ring_info'));
  await setSel('#spline1_hex_preset', 'inch:12.7:13.75');
  await settle();
  p = await params();
  check('REV rounded hex: corners sent', await js("document.getElementById('spline1_rounded').checked")
    && await shown('#spline1_ac_row') && p.spline_rounded === '1' && p.spline_ac === '13.75', p);
  await setSel('#spline1_af', '12');
  check('a typed size shows Custom', (await val('#spline1_hex_preset')) === '');
  await setSel('#spline1_hex_preset', 'metric:17');
  await settle();
  check('17 mm hex: DIN 471 17, sharp', (await val('#spline1_series')) === 'metric'
    && !(await js("document.getElementById('spline1_rounded').checked")) && (await text('#spline1_ring_info')).includes('DIN 471 17'),
    await text('#spline1_ring_info'));
  const hexSvg = await js(`fetch('/download/svg?' + new URLSearchParams(buildParams())).then(r => r.status)`);
  check('the hex draws', hexSvg === 200, hexSvg);
  // every Retention method on a hex bar: one screw, on the +X flat
  check('hex: Retention is free', !(await js("document.getElementById('hub1_retention').disabled"))
    && !(await shown('#hub1_spline_note')));
  await setSel('#hub1_retention', 'set_screw_std');
  await setSel('#hub1_screw_count', '2');
  check('…one or two screws, on its flats', (await js('activeScrew(1).count')) === 2
    && (await text('#hub1_shape_note')).includes('flats') && !(await js("document.getElementById('hub1_screw_count').disabled")),
    await text('#hub1_shape_note'));
  await setSel('#spline1_type', 'straight');
  check('a spline locks it to None', (await val('#hub1_retention')) === 'none' && await js("document.getElementById('hub1_retention').disabled"));
  await setSel('#spline1_type', 'hex');
  check('…and back to hex brings the screw back', (await val('#hub1_retention')) === 'set_screw_std'
    && !(await js("document.getElementById('hub1_retention').disabled")), await val('#hub1_retention'));
  await js('saveSettings()');
  await load(BASE + '/');
  check('reload keeps the hex bar', (await val('#spline1_type')) === 'hex' && (await val('#spline1_af')) === '17'
    && (await val('#spline1_hex_preset')) === 'metric:17', [await val('#spline1_type'), await val('#spline1_af'), await val('#spline1_hex_preset')]);
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=8&bore_shape=spline&spline_type=hex&spline_af=12.7&spline_series=inch&spline_rounded=1&spline_ac=13.75');
  await settle();
  check('a hex link', (await val('#spline1_hex_preset')) === 'inch:12.7:13.75' && (await val('#bore')) === '12.755',
    [await val('#spline1_hex_preset'), await val('#bore')]);

  // ── the Spline card in 3D Mode: the shaft, rings and washers in the view ──
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=40&bore=8&bore_shape=spline&spline_type=straight&spline_n=6&spline_minor=23&spline_major=26&spline_width=6&spline_ring_top=1&spline_ring_bottom=1&spline_washer=1&hub_od=44&hub_height=12');
  await js("(() => { const d = document.getElementById('dual_enable'); if (d.checked) d.click(); const f = document.getElementById('feature_build'); if (!f.checked) f.click(); })()");
  check('the Spline card shows in 3D Mode', await js("getComputedStyle(document.getElementById('spline1_card')).display !== 'none'"));
  check('…its rings from the link', await js("document.getElementById('spline1_ring_top').checked && document.getElementById('spline1_ring_bottom').checked"));
  check('the shaft, rings and washers load in the 3D view', await waitFor('threeSplineParts.length === 3', 20000),
        await js('threeSplineParts.length'));
  await js("document.getElementById('spline1_show_shaft').click()");
  check('Show sample shaft off: gone', await waitFor('threeSplineParts.length === 0 && threeModel !== null', 20000));
  await setSel('#bore1_shape', 'round');
  check('no spline: no Spline card', await js("getComputedStyle(document.getElementById('spline1_card')).display === 'none'"));

  // ── UXReview 2026-12-12, the owner's "ux pulley rec": M2, B2, B3's limit line, M9's rows ──
  await js("localStorage.clear()");
  await load(BASE + '/?family=GT&pitch=2M&teeth=20&bore=5');
  await js("(() => { const d = document.getElementById('dual_enable'); if (d.checked) d.click(); const f = document.getElementById('feature_build'); if (!f.checked) f.click(); })()");
  await settled('3D, one pulley');
  await js("document.getElementById('hub1-arrow').focus()");
  check('M2: the Hub ▼ is a named button the keyboard reaches',
    await js("document.activeElement.id === 'hub1-arrow' && document.activeElement.getAttribute('aria-label') === 'Hub settings'"));
  const hubOpen = "document.getElementById('hub1-body').classList.contains('open') && document.getElementById('hub1-arrow').getAttribute('aria-expanded') === 'true'";
  const wasOpen = await js(hubOpen);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
  check('…Enter opens the card, and the button says so', !wasOpen && await waitFor(hubOpen, 3000),
    await js("document.getElementById('hub1-arrow').getAttribute('aria-expanded')"));
  await js("(() => { const h = document.getElementById('hub1_enabled'); if (!h.checked) h.click(); })()");
  await settled('the hub on');
  const hub0 = await val('#hub1_od');
  await setSel('#bore', '55');
  await settled('a 55 mm bore');
  check('B2: a hub nobody typed follows the bore', (await val('#hub1_od')) === '110.0', [hub0, await val('#hub1_od')]);
  check('B3: the Bore line measures from the root, less 1.5 mm of wall a side',
    (await text('#bore-warn-1')).includes('root diameter 10.70 mm, less 1.5 mm of wall each side'), await text('#bore-warn-1'));
  await setSel('#bore', '5');
  await settled('the bore put right');
  check('B2: …and comes back when the bore is put right', (await val('#hub1_od')) === hub0, [hub0, await val('#hub1_od')]);
  const dimRows = await js("[...document.querySelectorAll('#dims-table tr')].map(r => r.textContent)");
  check('M9: the readout shows the bore and the hub as built', dimRows.some(r => r.startsWith('Bore') && r.includes('5.00 mm'))
    && dimRows.some(r => r.startsWith('Hub diameter') && r.includes(`${Number(hub0).toFixed(2)} mm`)), dimRows);
  await setSel('#hub1_od', '30');
  await setSel('#bore', '55');
  await setSel('#bore', '8');
  await settled('a typed hub');
  check('B2: a hub the user typed stays theirs', (await val('#hub1_od')) === '56', await val('#hub1_od'));

  finish(errors);
  ws.close(); chrome.kill();
}

function finish(errors) {
  for (const r of results) console.log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.ok ? '' : '  -> ' + String(JSON.stringify(r.detail)).slice(0, 600)}`);
  console.log(`page errors: ${errors.length ? JSON.stringify(errors.slice(0, 5)) : 'none'}`);
  console.log(`${results.filter(r => r.ok).length}/${results.length} passed`);
  process.exitCode = results.every(r => r.ok) ? 0 : 1;   // a failed check fails the run
}
main().catch(e => { console.error(e); finish([]); chrome.kill(); process.exit(1); });

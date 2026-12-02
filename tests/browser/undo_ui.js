// Drives Undo / Redo (the Sprocket app's) in headless Chrome over CDP with
// real mouse and key events: a new page has nothing to undo, one typed field
// or one click is one step, the tooltips name the change, Ctrl+Z / Ctrl+Y,
// a new change drops the redo, and the page's own follow-ups (an automatic
// clearance height) fold into the step that caused them.
//
// Needs a running app (tokens off is fine):
//   QUEUE_DISABLED=1 python app.py --port 5197 --no-debug
//   node tests/browser/undo_ui.js http://127.0.0.1:5197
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
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'cdp-undo-'));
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
  // A real click: pointer events land where a user's would.
  const click = async sel => {
    const r = await js(`(() => { const e = document.querySelector('${sel}'); e.scrollIntoView({block:'center'});
      const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; })()`);
    for (const type of ['mousePressed', 'mouseReleased'])
      await send('Input.dispatchMouseEvent', { type, x: r[0], y: r[1], button: 'left', clickCount: 1 });
  };
  // Typing into a field: focus, the new value (as keystrokes), then leave it.
  const type = async (sel, value) => {
    await click(sel);
    await js(`document.querySelector('${sel}').select()`);
    await send('Input.insertText', { text: String(value) });
    await sleep(500);                                 // a moment in the field, as a person types
    await js(`document.querySelector('${sel}').blur()`);
    await settled(`typing ${sel}`);
  };
  const key = async (k, code) => {
    await js('document.activeElement && document.activeElement.blur()');
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, modifiers: 2, windowsVirtualKeyCode: k.toUpperCase().charCodeAt(0) });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, modifiers: 2, windowsVirtualKeyCode: k.toUpperCase().charCodeAt(0) });
    await settled(`Ctrl+${k}`);
  };
  const val = sel => js(`document.querySelector('${sel}').value`);
  const steps = () => js('undoStack.length');
  const idle = () => waitFor('!restoringHistory', 5000);

  await send('Runtime.enable'); await send('Page.enable');
  await load(BASE + '/');
  await js("localStorage.clear()");
  await load(BASE + '/?family=HTD&pitch=5M&teeth=20&bore=8');

  check('a new page has nothing to undo', await js("document.getElementById('undo_btn').disabled && document.getElementById('redo_btn').disabled"));

  // ── one typed field is one step, named in the tooltip ──
  await type('#teeth', 24);
  check('typing Teeth is one step', (await steps()) === 1, await steps());
  const title = await js("document.getElementById('undo_btn').title");
  check('the tooltip names it', /20 → 24/.test(title) && title.includes('(Ctrl+Z)'), title);

  // several updates while in one field are still one step
  await click('#bore');
  await js("document.querySelector('#bore').select()");
  await send('Input.insertText', { text: '9' }); await settled('9, still in the field');
  await js("document.querySelector('#bore').select()");
  await send('Input.insertText', { text: '10' }); await settled('10, still in the field');
  await js("document.querySelector('#bore').blur()"); await settled('leaving the bore');
  check('one visit to a field is one step, however many edits', (await steps()) === 2, await steps());

  // ── undo, redo ──
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo puts the bore back', (await val('#bore')) === '8', await val('#bore'));
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo again puts Teeth back', (await val('#teeth')) === '20', await val('#teeth'));
  check('…and nothing is left to undo', await js("document.getElementById('undo_btn').disabled"));
  await click('#redo_btn'); await idle(); await settled('undo or redo');
  check('Redo brings Teeth back', (await val('#teeth')) === '24', await val('#teeth'));
  check('Redo tooltip names the next change', /Redo .*8 → 10/.test(await js("document.getElementById('redo_btn').title")),
        await js("document.getElementById('redo_btn').title"));

  // ── keys ──
  await key('z', 'KeyZ'); await idle();
  check('Ctrl+Z undoes', (await val('#teeth')) === '20', await val('#teeth'));
  await key('y', 'KeyY'); await idle();
  check('Ctrl+Y redoes', (await val('#teeth')) === '24', await val('#teeth'));

  // ── a new change forks the future ──
  await type('#bore', '12');
  check('a new change drops the redo', await js("document.getElementById('redo_btn').disabled"));

  // ── one click is one step, knock-ons included ──
  const before = await steps();
  const dualWas = await js("document.getElementById('dual_enable').checked");
  await click('#dual_enable'); await settled('two pulleys');
  check('toggling Two Pulley Drive is one step', (await steps()) === before + 1, [before, await steps()]);
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo puts it back', (await js("document.getElementById('dual_enable').checked")) === dualWas);
  check('…with the Pulley 2 panel to match',
    (await js("document.getElementById('panel2').classList.contains('hidden')")) === !dualWas);

  // ── a state the page is about to correct is never a step ──
  // Min sets a rounded-up centre, then snaps it to a whole belt 3 s later:
  // only the settled centre is a step, and Undo goes back to before Min.
  await js("(() => { const d = document.getElementById('dual_enable'); if (!d.checked) d.click(); })()");
  await settled('two pulleys');
  await type('#center_distance', '150');                    // (settled: the 3 s snap has landed)
  const cBefore = await val('#center_distance'), sMin = await steps();
  await click('#min_distance_btn');
  check('while the snap is pending, Undo offers the change in progress',
    await waitFor("(document.getElementById('undo_btn').title || '').includes('in progress')"), await js("document.getElementById('undo_btn').title"));
  check('…and no step is recorded yet', (await steps()) === sMin, [sMin, await steps()]);
  await settled('the snap');
  check('Min is one step once it settles', (await steps()) === sMin + 1, [sMin, await steps()]);
  const cMin = await val('#center_distance');
  check('…at the snapped centre', parseFloat(cMin) < parseFloat(cBefore), [cBefore, cMin]);
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo returns to the centre before Min', (await val('#center_distance')) === cBefore, [cBefore, await val('#center_distance')]);
  await click('#redo_btn'); await idle(); await settled('undo or redo');
  check('Redo returns to the snapped centre, not the rounded one', (await val('#center_distance')) === cMin, [cMin, await val('#center_distance')]);
  // Undo while the snap is still pending drops the change entirely
  const sPend = await steps();
  await click('#min_distance_btn');
  check('…the snap pending again', await waitFor("(document.getElementById('undo_btn').title || '').includes('in progress')"));
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo during a pending snap drops the change', (await val('#center_distance')) === cMin && (await steps()) === sPend,
        [cMin, await val('#center_distance'), sPend, await steps()]);

  // Teeth under the minimum are clamped a second later: one step, the clamped one
  const t0 = await val('#teeth'), sT = await steps();
  await type('#teeth', '3');                                  // (settled: clamped a second later)
  const tMin = await val('#teeth');
  check('teeth under the minimum settle to the minimum as one step', tMin !== '3' && (await steps()) === sT + 1, [tMin, sT, await steps()]);
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo goes back to the teeth before, never to 3', (await val('#teeth')) === t0, [t0, await val('#teeth')]);

  // ── the automatic clearance height folds into the change that moved it ──
  await js("localStorage.clear()");
  await load(BASE + '/?family=Imperial&pitch=MXL&teeth=20&bore=5');
  await waitFor("document.getElementById('clearance_height').value === '2.5' || document.getElementById('clearance_height').value !== '0.5'", 6000);
  await js("(() => { const fb = document.getElementById('feature_build'); if (!fb.checked) fb.click(); })()");
  await settled('3D Mode');
  const s0 = await steps(), ch0 = await val('#clearance_height');
  await type('#belt_height', '4.8');
  check('belt width and its automatic clearance are one step', (await steps()) === s0 + 1, [s0, await steps()]);
  check('…the clearance followed', (await val('#clearance_height')) === '2.3', await val('#clearance_height'));
  await click('#undo_btn'); await idle(); await settled('undo or redo');
  check('Undo puts both back', (await val('#belt_height')) === '10' && (await val('#clearance_height')) === ch0,
        [await val('#belt_height'), await val('#clearance_height'), ch0]);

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

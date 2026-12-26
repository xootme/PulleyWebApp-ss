// Drives the download window and token UI (cct_common's static/cct/tokens.js, index.html
// openDownloadWindow) end to end in headless Chrome over CDP — no Playwright
// needed; Node's built-in WebSocket speaks CDP directly.
//
// Needs a running app. With tokens on, a fresh log dir (the test expects a
// new account with the 10-token signup grant (cct_common 0.98.0)) and no Resend key, so the
// sign-in link lands in <log dir>/server_errors.log:
//
//   TOKENS_ENABLED=1 PULLEY_LOG_DIR=<tmp> QUEUE_DISABLED=1 \
//     GOOGLE_CLIENT_ID=test GOOGLE_CLIENT_SECRET=test python app.py --port 5099 --no-debug
//   node tests/browser/tokens_ui.js http://127.0.0.1:5099 <tmp> <python>
//
// And with tokens off (same command without TOKENS_ENABLED), add `off`:
//   node tests/browser/tokens_ui.js http://127.0.0.1:5099 <tmp> <python> off
//
// <python> is the app's interpreter; it is used to read the finished zips
// and, for the buy-dialog check, to lower the test account's balance.
const { spawn, execFileSync } = require('child_process');
const os = require('os');
const path = require('path');
const fs = require('fs');

const [BASE, LOGDIR, PY, MODE] = process.argv.slice(2);
const ERRLOG = path.join(LOGDIR, 'server_errors.log');
const APPDIR = path.resolve(__dirname, '..', '..');
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const { CHROME_FLAGS } = require('./lib/chrome_flags');
// WebGL in software (SwiftShader), not the GPU: msi's GPU, run over ssh at night, lost contexts
// until Chrome blocked WebGL for the page, failing whichever harness needed the 3D view next
// (undo_ui 10-28, bore_ui 10-29); the same runs here passed.
const SOFTWARE_GL = ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'];
// Chrome picks a free debug port and writes it to DevToolsActivePort: harnesses run side by side
const devPort = () => { try { return Number(fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]); } catch (e) { return 0; } };
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'cdp-tok-'));
const chrome = spawn(CHROME, [...CHROME_FLAGS, ...SOFTWARE_GL,
  `--user-data-dir=${profile}`, '--window-size=1400,1000', 'about:blank']);
const sleep = ms => new Promise(r => setTimeout(r, ms));
const results = [];
const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); };

// Extensions of the files in the newest zip the app has written.
function newestZip() {
  const out = execFileSync(PY, ['-c', `
import glob, os, zipfile, json
zs = sorted(glob.glob(os.path.join(r"${LOGDIR}", "results", "*", "*.zip")), key=os.path.getmtime)
print(json.dumps(sorted(zipfile.ZipFile(zs[-1]).namelist()) if zs else []))`]).toString();
  return JSON.parse(out);
}
const zipCount = () => Number(execFileSync(PY, ['-c', `
import glob, os
print(len(glob.glob(os.path.join(r"${LOGDIR}", "results", "*", "*.zip"))))`]).toString());
const countExt = names => names.reduce((m, n) => { const e = n.split('.').pop(); m[e] = (m[e] || 0) + 1; return m; }, {});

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
  const fire = expr => js(`setTimeout(() => { ${expr}; }, 0); true`);
  const waitFor = async (expr, ms = 20000) => {
    const t = Date.now();
    while (Date.now() - t < ms) { try { if (await js(expr)) return true; } catch (e) {} await sleep(250); }
    return false;
  };
  const load = async url => {
    await send('Page.navigate', { url });
    await waitFor("document.readyState === 'complete'");
    await js('window.cctTokens ? window.cctTokens.ready : true');
    if (await js("typeof pageIdle === 'function'")) await settled(url);   // the sign-in page has no idle hook
  };
  const dialogTitle = () => js("document.querySelector('.cct-dialog-title')?.textContent || ''");
  const goLabel = () => js("document.querySelector('.cct-dl .cct-btn-primary')?.textContent || ''");
  const tiers = () => js("[...document.querySelectorAll('.cct-tier')].map(t => t.textContent)");
  const parts = () => js("[...document.querySelectorAll('.cct-dl-parts .cct-check')].map(l => l.textContent.trim())");
  const allTicked = () => js("[...document.querySelectorAll('.cct-dl input[type=checkbox]')].every(c => c.checked)");
  const tick = (idsel, on) => js(`(() => { const c = document.getElementById('${idsel}'); if (c.checked !== ${on}) c.click(); })()`);
  const labelSettles = async () => { await settled('the price'); await waitFor("!(document.querySelector('.cct-dl .cct-btn-primary')?.textContent || '').includes('…')"); return goLabel(); };
  const openWindow = async () => { await fire('openDownloadWindow()'); await waitFor("!!document.querySelector('.cct-dl')"); return labelSettles(); };
  const closeWindow = () => js("document.querySelector('.cct-dialog-overlay')?.remove()");
  const history = () => js("fetch('/api/account/history?limit=200').then(r => r.json())");
  const balance = () => js("fetch('/api/account').then(r => r.json()).then(d => d.balance)");
  // A zip job is over when a new zip is in and the busy overlay and the progress box are
  // gone. (Waiting for the progress box to show, then go, missed one that came and went
  // between polls on a busy machine, and the downloads were read before the zip was in.)
  const waitJob = async () => {
    const zips = zipCount();
    const t = Date.now();
    while (Date.now() - t < 240000) {
      if (zipCount() > zips && await js("document.getElementById('progress-modal-overlay').style.display !== 'flex'"
                                        + " && document.getElementById('loading-overlay').style.display !== 'flex'")) break;
      await sleep(300);
    }
    await settled('the zip');
  };
  const setMode3D = on => js(`(() => { const e = document.getElementById('feature_build'); if (e.checked !== ${on}) e.click(); })()`);
  const bumpTeeth = by => js(`(() => { const t = document.getElementById('teeth'); t.value = String(Number(t.value) + ${by});
    t.dispatchEvent(new Event('input', {bubbles:true})); t.dispatchEvent(new Event('change', {bubbles:true})); })()`);

  await send('Runtime.enable'); await send('Page.enable');
  await load(BASE + '/');
  await settled(BASE + '/');
  await js(`(() => { const on = id => { const e = document.getElementById(id); if (e && !e.checked) e.click(); };
    on('feature_build'); on('dual_enable'); on('spokes1_enabled'); on('flange1_enabled');
    on('flange1_3dprint'); on('flange1_top_separate'); })()`);  // separate top flange: a part of its own
  await settled('the parts on');

  if (MODE === 'off') {
    check('tokens off: account box hidden', await js("document.getElementById('cct-account').hidden"));
    const label = await openWindow();
    check('tokens off: tiers carry no token counts', JSON.stringify(await tiers()) === JSON.stringify(['CAD shape', '3D printing shape', '2D drawings']), await tiers());
    check('tokens off: button counts files, not tokens', /^Download zip \(\d+ files\)$/.test(label), label);
    await js("document.querySelector('.cct-dl .cct-btn-primary').click()");
    await waitJob();
    const names = newestZip();
    check('tokens off: zip written with every part', names.length >= 10, names);
    finish(errors); ws.close(); chrome.kill(); return;
  }

  // 1. signed out: the window asks for sign-in
  check('signed out: header offers Sign in', await js("document.querySelector('#cct-account .cct-btn-primary')?.textContent === 'Sign in'"));
  check('signed out: window button says Sign in to download', (await openWindow()) === 'Sign in to download');
  await js("document.querySelector('.cct-dl .cct-btn-primary').click()");
  await waitFor("document.querySelector('.cct-dialog-title')?.textContent === 'Sign in to download'");
  check('signed out: sign-in dialog opens', (await dialogTitle()) === 'Sign in to download');
  // The server is started with GOOGLE_CLIENT_ID/SECRET set (see the header):
  // Google is offered, the others (unset) aren't. Not clicked — it leaves for Google.
  check('sign-in dialog offers Continue with Google, and only that',
        await js(`(() => { const b = [...document.querySelectorAll('.cct-dialog .cct-oauth-btn')];
          return b.length === 1 && b[0].textContent === 'Continue with Google'
            && !!b[0].querySelector('svg.cct-oauth-icon')                  // Google's logo
            && b[0].getAttribute('href').startsWith('/account/oauth/google/start?next=%2F'); })()`));
  check('sign-in dialog: offers 10 free tokens',
        await js("document.querySelector('.cct-dialog .cct-dialog-offer')?.textContent === 'Get 10 free tokens when you sign up.'"));
  check('sign-in dialog: one expiry rule, reset by signing in',
        await js("[...document.querySelectorAll('.cct-dialog .cct-dialog-note')].some(n => n.textContent.includes('expire after 5 years without a sign-in') && n.textContent.includes('clock resets'))"));
  check('sign-in dialog: "or" before the email field',
        await js("!!document.querySelector('.cct-dialog .cct-oauth-or + .cct-dialog-text')"));
  await js("document.querySelector('.cct-input').value = 'ui-test@example.com'");
  await js("document.querySelector('.cct-dialog .cct-btn-primary').click()");
  await waitFor("document.querySelector('.cct-dialog-text')?.textContent.startsWith('Check your inbox')");
  await js("document.querySelector('.cct-dialog .cct-btn-primary').click()");
  const link = [...fs.readFileSync(ERRLOG, 'utf8').matchAll(/(http:\/\/\S+\/account\/login\?token=[A-Za-z0-9_-]+(?:&next=\S+)?)/g)].pop();
  check('sign-in link logged (dev, no Resend key)', !!link);
  await load(link[1]);
  await js("window.__beforeSubmit = true; document.querySelector('button[type=submit]').click()");
  await waitFor('!window.__beforeSubmit && document.readyState === "complete"', 30000);   // the page it goes to
  await settled('signed in'); await js('window.cctTokens.ready');
  check('signed in: header shows email and 10 tokens',
        await js("document.querySelector('.cct-account-email')?.textContent === 'ui-test@example.com' && document.getElementById('cct-balance')?.textContent === '10 tokens'"));
  // On a phone the title bar also holds the address and the balance: the page stays as wide as the screen (12-26).
  for (const width of [390, 360]) {
    await send('Emulation.setDeviceMetricsOverride', { width, height: 844, deviceScaleFactor: 2, mobile: true });
    check(`signed in: a ${width} px phone's page is as wide as the screen`,
          await waitFor(`document.documentElement.scrollWidth === ${width}`, 5000), await js('document.documentElement.scrollWidth'));
  }
  await send('Emulation.clearDeviceMetricsOverride');
  // Named shares (cct_common 0.61.0) ship off: no Share button and no My account menu.
  const shares = await js("[!!document.getElementById('cct-share'), !!document.getElementById('cct-account-menu')].join()");
  check(`named_shares off: the header has no Share and no account menu (${shares})`, shares === 'false,false');
  // Clicking the balance opens the token dialog: count, expiry dates, the
  // sign-in note, and Buy tokens: the buy_url business setting (cct_common.settings),
  // the site's buy page, whether or not this run has a payment provider.
  await js("document.getElementById('cct-balance').click()");
  await waitFor("document.querySelector('.cct-dialog-title')?.textContent === 'Your tokens'");
  check('balance click: token dialog shows the count',
        await js("document.querySelector('.cct-token-count')?.textContent.trim() === '10 tokens'"));
  check('balance click: one expiry date',
        await js("/^Unused tokens expire \\w+ \\d+, \\d{4}$/.test(document.querySelector('.cct-token-expiry')?.textContent || '')"));
  check('balance click: says sign-ins push the date out',
        await js("[...document.querySelectorAll('.cct-dialog .cct-dialog-note')].some(n => n.textContent.includes('moves out every time you sign in') && n.textContent.includes('5 years'))"));
  check('balance click: free tokens are marked non-refundable',
        await js("[...document.querySelectorAll('.cct-dialog .cct-dialog-note')].some(n => n.textContent.includes('10 of your tokens are free ones') && n.textContent.includes(\"can't be refunded\"))"));
  check('balance click: Buy tokens goes to the buy_url setting',
        await js("[...document.querySelectorAll('.cct-dialog .cct-btn')].some(b => b.textContent === 'Buy tokens') && cctTokens.buyUrl === 'https://cheapcadtools.com/account/buy'"),
        await js('cctTokens.buyUrl'));
  await js("[...document.querySelectorAll('.cct-dialog .cct-btn')].find(b => b.textContent === 'Close').click()");
  await sleep(300);
  await js(`(() => { const on = id => { const e = document.getElementById(id); if (e && !e.checked) e.click(); };
    on('feature_build'); on('dual_enable'); on('spokes1_enabled'); on('flange1_enabled');
    on('flange1_3dprint'); on('flange1_top_separate'); })()`);  // separate top flange: a part of its own
  await settled('the parts on');

  // 2. the 3D window
  let label = await openWindow();
  check('3D: three tier sections with token labels', JSON.stringify(await tiers()) ===
        JSON.stringify(['4 tokens · CAD shape', '3 tokens · 3D printing shape', '2 tokens · 2D drawings']), await tiers());
  const p3 = await parts();
  check('3D: parts list has both pulleys, belt and flanges', p3.some(p => p.startsWith('Pulley 1')) && p3.some(p => p.startsWith('Pulley 2')) && p3.includes('Belt') && p3.some(p => p.startsWith('Pulley 1 flanges')), p3);
  check('3D: everything ticked by default', await allTicked());
  check('3D: red note above the prices', await js("(() => { const n = document.querySelector('.cct-dl .cct-dl-costnote'); const t = document.querySelector('.cct-dl .cct-tier'); return !!n && n.textContent === 'Adding more complicated output files increases the token cost.' && getComputedStyle(n).color === 'rgb(192, 57, 43)' && !!(n.compareDocumentPosition(t) & Node.DOCUMENT_POSITION_FOLLOWING); })()"));
  check('3D: button shows 4 tokens', label === 'Download zip (4 tokens)', label);
  check('3D: balance line 10 → 6', (await js("document.querySelector('.cct-dl-status').textContent")) === 'Balance: 10 → 6.');
  await tick('cct-fmt-step', false);
  check('untick STEP: 3 tokens', (await labelSettles()) === 'Download zip (3 tokens)');
  await tick('cct-fmt-stl', false);
  check('untick STL: 2 tokens', (await labelSettles()) === 'Download zip (2 tokens)');
  check('untick STL: flange row greyed, says how to include it', await js(`(() => {
    const cb = document.getElementById('cct-part-fl1');
    return cb.disabled && cb.closest('label').classList.contains('cct-check-off')
      && cb.closest('label').textContent.includes('tick STL to include'); })()`));
  await tick('cct-fmt-stl', true); await labelSettles();
  check('re-tick STL: flange row back, still ticked', await js(`(() => {
    const cb = document.getElementById('cct-part-fl1');
    return !cb.disabled && cb.checked && cb.closest('label').textContent.includes('STL only'); })()`));
  await tick('cct-fmt-stl', false); await labelSettles();
  await tick('cct-fmt-svg', false); await tick('cct-fmt-dxf', false);
  check('untick all: nothing to download, disabled', (await labelSettles()) === 'Nothing to download' &&
        await js("document.querySelector('.cct-dl .cct-btn-primary').disabled"));
  for (const f of ['step', 'stl', 'svg', 'dxf']) await tick(`cct-fmt-${f}`, true);
  check('re-tick: 4 tokens again', (await labelSettles()) === 'Download zip (4 tokens)');

  // 3. download: one zip, one charge
  let before = (await history()).length;
  // The spinner is up only until the server answers with a job id; a starved harness (the 11-02
  // night, a 1-CPU crawl) looked after it had gone. The page notes it the moment it shows.
  await js(`(() => {
    const ov = document.getElementById('loading-overlay'), tx = document.getElementById('loading-text');
    window._sawBuilding = false;
    window._buildingSeen = new MutationObserver(() => {
      if (ov.style.display === 'flex' && tx.textContent.startsWith('Building your files')) window._sawBuilding = true;
    });
    window._buildingSeen.observe(ov, { attributes: true, attributeFilter: ['style'] });
  })()`);
  await js("document.querySelector('.cct-dl .cct-btn-primary').click()");
  check('zip: a spinner shows while the files are built', await waitFor('window._sawBuilding', 3000));
  await js('window._buildingSeen.disconnect()');
  await waitJob();
  const h = (await history()).slice(0, (await history()).length - before);
  check('zip: exactly one spend of 4 for STEP', h.length === 1 && h[0].kind === 'spend' && h[0].amount === -4 && h[0].fmt === 'step', h);
  check('balance 6', (await balance()) === 6);
  const names = newestZip();
  const ext = countExt(names);
  // one assembly file holds both pulleys and the belt (2026-10-06, small_step assemble)
  check('zip: STEP for both pulleys and the belt, as one assembly', ext.step === 1 && names.includes('HTD-3M-20T-30T.step'), names);
  check('zip: STL for both pulleys, belt and flange', ext.stl >= 4, names);
  check('zip: SVG and DXF for both pulleys and belt', ext.svg >= 3 && ext.dxf >= 3, names);
  check('header shows 6 tokens', await waitFor("document.getElementById('cct-balance')?.textContent === '6 tokens'", 5000));

  label = await openWindow();
  check('same design again: already paid', label === 'Download zip (already paid)', label);
  await closeWindow();

  // 4. the 2D window: drawings only
  await setMode3D(false); await settled('2D');
  label = await openWindow();
  check('2D: only the drawings tier', JSON.stringify(await tiers()) === JSON.stringify(['2 tokens · 2D drawings']), await tiers());
  check('2D: no cost note with a single tier', await js("!document.querySelector('.cct-dl .cct-dl-costnote')"));
  const p2 = await parts();
  check('2D: parts include the whole-drive drawing', p2.some(p => p.startsWith('Whole drive drawing')), p2);
  check('2D: already paid through the STEP purchase', label === 'Download zip (already paid)', label);
  before = (await history()).length;
  await js("document.querySelector('.cct-dl .cct-btn-primary').click()");
  await waitJob();
  const h2 = (await history()).slice(0, (await history()).length - before);
  check('2D zip: free (logged, nothing spent)', h2.length === 1 && h2[0].kind === 'download' && h2[0].amount === 0, h2);
  const n2 = countExt(newestZip());
  check('2D zip: drawings only', !n2.step && !n2.stl && n2.svg >= 3 && n2.dxf >= 4, n2);

  // 5. a changed design costs again
  await bumpTeeth(2); await settled('2 more teeth');
  label = await openWindow();
  check('changed design: 2D zip priced at 2 tokens', label === 'Download zip (2 tokens)', label);
  await closeWindow();

  // 6. short of tokens
  execFileSync(PY, ['-c', `
from cct_common.tokens import TokenStore
s = TokenStore(r"${path.join(LOGDIR, 'accounts.sqlite3')}")
a = s.account_by_email("ui-test@example.com")
s.credit(a, -(s.balance(a) - 1), kind="adjust", detail="browser test")`], { cwd: APPDIR });
  await js('cctTokens.refresh()');
  await setMode3D(true); await settled('3D Mode');
  label = await openWindow();
  check('low balance: status says what you have', (await js("document.querySelector('.cct-dl-status').textContent")) === 'You have 1 token.',
        await js("document.querySelector('.cct-dl-status').textContent"));
  await js("document.querySelector('.cct-dl .cct-btn-primary').click()");
  await waitFor("document.querySelector('.cct-dialog-title')?.textContent === 'Not enough tokens'");
  check('low balance: buy dialog', (await dialogTitle()) === 'Not enough tokens');

  // 7. one failure, one row (cct_common 0.31.1): a failed job is reported with its id
  //    (before the progress box clears it), so the server folds it into its own row;
  //    a start whose error answer the server kept isn't reported again
  await js("document.querySelectorAll('.cct-dialog-overlay').forEach(o => o.remove()); true");
  const sent = await js(`(async () => {
    const sent = [], realFetch = window.fetch, realReport = window.cctReportDownloadFailure;
    const answer = (body, status, headers = {}) => new Response(JSON.stringify(body),
      { status, headers: { 'Content-Type': 'application/json', ...headers } });
    window.cctReportDownloadFailure = r => sent.push({ job_id: r.job_id, error: r.error });
    try {
      window.fetch = async (url, o) => String(url).includes('/api/download-status/')
        ? answer({ status: 'failed', error: 'Generation failed' }, 200) : realFetch(url, o);
      _currentJobInfo = { route: '/api/download/step-async', params: {}, t0: Date.now() };
      _currentJobId = 'job-ui-test';
      pollJobStatus();
      await new Promise(r => setTimeout(r, 1500));
      window.fetch = async (url, o) => String(url).includes('/api/download/step-async')
        ? answer({ error: 'refused' }, 400, { 'X-CCT-Download-Failure': 'kept' }) : realFetch(url, o);
      _startAsyncJob('/api/download/step-async', {}, null);
      await new Promise(r => setTimeout(r, 1500));
    } finally { window.fetch = realFetch; window.cctReportDownloadFailure = realReport; closeErrorModal(); }
    return sent;
  })()`);
  check('failed job: reported once, with its job id', sent.length >= 1 && sent[0].job_id === 'job-ui-test'
        && sent[0].error === 'Generation failed', sent);
  check('a start the server kept: not reported again', sent.length === 1, sent);

  // 8. a dropped poll (no answer at all: fetch rejects with a TypeError, as Sprocket's lost
  //    paid download did) is asked again, and the download goes on: not reported, no error
  const dropped = await js(`(async () => {
    const realFetch = window.fetch, realReport = window.cctReportDownloadFailure, sent = [];
    let polls = 0;
    window.cctReportDownloadFailure = r => sent.push(r.error);
    try {
      window.fetch = async (url, o) => {
        if (!String(url).includes('/api/download-status/')) return realFetch(url, o);
        if (++polls === 1) throw new TypeError('Failed to fetch');
        return new Response(JSON.stringify({ status: 'done', mirrored: true }),   // mirrored: no file saved
          { status: 200, headers: { 'Content-Type': 'application/json' } });
      };
      _currentJobInfo = { route: '/api/download/bundle', params: {}, t0: Date.now() };
      _currentJobId = 'job-dropped-poll';
      _pollErrors = 0;
      pollJobStatus();
      const t0 = Date.now();
      while (polls < 2 && Date.now() - t0 < 5000) await new Promise(r => setTimeout(r, 100));
      await new Promise(r => setTimeout(r, 300));          // the done answer handled
    } finally { window.fetch = realFetch; window.cctReportDownloadFailure = realReport; }
    const err = document.getElementById('error-modal-overlay');
    const shown = !!err && err.style.display !== 'none' && err.style.display !== '';
    closeErrorModal();
    return { polls, sent, shown, toast: (document.getElementById('cct-toast') || {}).textContent || '' };
  })()`);
  check('a dropped poll is asked again and the download goes on', dropped.polls === 2 && !dropped.sent.length
        && !dropped.shown && dropped.toast.includes('Sent to your CAD app'), dropped);
  // the page logs the poll this check dropped; that one isn't a page error
  const own = errors.findIndex(e => e.startsWith('Poll error: TypeError: Failed to fetch'));
  if (own >= 0) errors.splice(own, 1);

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

// (A module, not a harness: it lives in lib/, where tools/harnesses.py's list and
// tests/test_tooling.py's every-harness check don't look.)
// A page that never settles, explained: the wait on the page's idle hook (index.html's pageIdle)
// that roundtrip_ui runs on every load, and the report it fails with when the page is still busy
// after the time it allows.
//
// The night of 2026-11-27 failed on msi with only "the page never settled in 60 s (/); it waits on
// {startUp:true, fetches:[/api/account,/api/splines]}" before design 1007; the same commit passed
// the next night, and nothing said whether the server or the browser had held the two requests.
// The owner, 2026-11-30, "pulley night diag b": the failure now also says
//   - each request the browser still has out (CDP's Network events), how long ago it was sent,
//     and whether its answer had begun (status, bytes so far);
//   - the last lines of the dev server's log (HARNESS_SERVER_LOG, set by tools/harnesses.py),
//     where the server writes a line for each request it has answered, with the time.
// Test tooling only: the wait is the same, nothing is retried, and the failure still fails.
const fs = require('fs');

const IDLE = "document.readyState === 'complete' && typeof pageIdle === 'function' && pageIdle()";
const WAITS = "typeof pageWaits === 'function' ? pageWaits() : null";
const LOG_LINES = 30;
const LINE_MAX = 300;
const URL_MAX = 160;

// The requests the browser has out, from CDP's Network events (event(m) gets every message).
function requestTracker(now = Date.now) {
  const out = new Map();
  return {
    event(m) {
      const p = m.params || {};
      const r = out.get(p.requestId);
      switch (m.method) {
        case 'Network.requestWillBeSent':     // a redirect keeps the request id and its first send
          out.set(p.requestId, { method: p.request.method, url: p.request.url, type: p.type,
                                 sent: r ? r.sent : now(), answered: null, status: null, bytes: 0 });
          break;
        case 'Network.responseReceived':
          if (r) { r.answered = now(); r.status = p.response && p.response.status; }
          break;
        case 'Network.dataReceived':
          if (r) r.bytes += p.dataLength || 0;
          break;
        case 'Network.loadingFinished':
        case 'Network.loadingFailed':
          out.delete(p.requestId);
          break;
      }
    },
    pending(at = now()) {
      return [...out.values()].sort((a, b) => a.sent - b.sent).map(r => ({
        method: r.method, url: r.url, type: r.type, ageS: (at - r.sent) / 1000,
        answeredS: r.answered === null ? null : (at - r.answered) / 1000, status: r.status, bytes: r.bytes }));
    },
  };
}

// The last lines of the server's log, or why there are none.
function logTail(file, n = LOG_LINES) {
  if (!file) return { file: null, lines: null, why: 'not given (HARNESS_SERVER_LOG is not set)' };
  try {
    const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/).filter(l => l.trim());
    return { file, lines: lines.slice(-n).map(l => l.length > LINE_MAX ? l.slice(0, LINE_MAX) + '…' : l), why: null };
  } catch (e) {
    return { file, lines: null, why: `unreadable (${e.code || e.message})` };
  }
}

const clip = u => (u.length > URL_MAX ? u.slice(0, URL_MAX) + '…' : u);
const secs = s => `${s.toFixed(1)} s`;

function stallMessage({ what, ms, waits, pending, log, at = new Date() }) {
  const lines = [`the page never settled in ${ms / 1000} s (${what}); it waits on ${JSON.stringify(waits)}`,
                 `at ${at.toTimeString().slice(0, 8)} (this machine's clock, as in the server's log)`];
  if (!pending) lines.push('requests the browser still has out: not tracked');
  else if (!pending.length) lines.push('requests the browser still has out: none');
  else {
    lines.push(`requests the browser still has out (${pending.length}):`);
    for (const r of pending)
      lines.push(`  ${r.method} ${clip(r.url)} [${r.type || '?'}] sent ${secs(r.ageS)} ago, `
                 + (r.answeredS === null ? 'no answer yet'
                    : `answer ${r.status} began ${secs(r.answeredS)} ago, ${r.bytes} bytes so far`));
  }
  if (log.lines) {
    lines.push(`the dev server's log, last ${log.lines.length} lines (${log.file}):`);
    lines.push(...(log.lines.length ? log.lines.map(l => '  ' + l) : ['  (empty)']));
  } else lines.push(`the dev server's log: ${log.why}${log.file ? ` (${log.file})` : ''}`);
  return lines.join('\n');
}

// A promise that fails after `ms` if it has not settled, with why() as its message (a function, so
// the message says what was true when time ran out). The msi night of 2026-12-17: parity_ui sat 30
// minutes on a Chrome call or page promise that never answered and left no output at all; a call
// with no answer now fails in a minute and says what it waited on.
function within(promise, ms, why) {
  let timer;
  const late = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(typeof why === 'function' ? why() : why)), ms);
  });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}

// Waits until the page is idle; after `ms`, throws the report.
async function settle({ js, sleep, what, ms = 60000, tracker = null, logFile = process.env.HARNESS_SERVER_LOG,
                        now = Date.now }) {
  const t = now();
  while (now() - t < ms) {
    if (await js(IDLE).catch(() => false)) return;
    await sleep(150);
  }
  const waits = await js(WAITS).catch(() => null);
  throw new Error(stallMessage({ what, ms, waits, pending: tracker ? tracker.pending(now()) : null,
                                 log: logTail(logFile) }));
}

module.exports = { requestTracker, logTail, stallMessage, settle, within, IDLE, WAITS };

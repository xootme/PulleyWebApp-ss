/**
 * cct_common/testing/format_check.js — the CCT formatting standard's check
 * (0.100.0; docs/FORMATTING.md section 9; the owner's "format 1 yes",
 * 2026-12-14). An app's browser harness runs it on an open page, so a page
 * that drifts from the standard fails that app's own gate:
 *
 *   const { formatCheck, formatLines } = require("../../cct_common/testing/format_check.js");
 *   const res = await formatCheck(page);                  // page: cdp.js's openPage()
 *   for (const line of formatLines(res)) console.log(line);
 *   c.check(res.findings.length === 0, "the page follows the CCT formatting standard");
 *
 * Each finding is { id, what }. The ids:
 *   titlebar      the title bar (body > header) is 54 ± 2 px high (on a screen wider than
 *                 600 px, measured as phone measures it:
 *                 on a phone it goes on two rows, docs/FORMATTING.md section 8)
 *   switch        the first item in .drive-bar is label.mode3d, its top within
 *                 12 px under the title bar
 *   tabs          no 2D/3D .preview-tab buttons
 *   default-look  no visible button, field or select with the browser's own
 *                 look: a 2 px outset/inset border, or 13.33 px text (a button
 *                 that shows no text, an icon, is judged by its border alone)
 *   autofix       Auto-fix buttons (.cct-autofix-btn) are #b91c1c, 12 px, 600
 *                 (not those in an .invalid-panel: their larger look waits on S4)
 *   fields        a card's number and text boxes and selects are 13 px with a
 *                 1 px #c8d0db border
 *   labels        a card field's label is 12 px 500, above its box;
 *                 beside it only inside a .cct-pair or .cct-pair-row
 *   css-order     cct_theme.css, then cct_layout.css, then the app's own sheets
 *                 (cct_common's other sheets, static/cct/*, e.g. cct_fonts.css, go anywhere)
 *   override      no rule in the app's own sheets has a selector the shared
 *                 sheets define (in the same @media): the shared look can't
 *                 arrive where an app restates it (tools/css_common.py --report
 *                 finds the same, from the files)
 *   phone         (opts.phone) nothing wider than the screen: run it at 390 px. The
 *                 screen is the smaller of innerWidth and screen.width, since a
 *                 phone (or Chrome's mobile emulation) lays a page with no
 *                 <meta name="viewport"> out 980 px wide and shrinks it; that
 *                 missing tag is a finding too
 *
 * opts.allow = { id: "why", ... } moves an id's findings to res.allowed, for a
 * known item the app hasn't fixed yet ("MM1: the switch, pending"): they are
 * printed every run as ALLOWED, so the drift stays in sight. opts.skip = [ids]
 * leaves a check out (only for a page that has no such part, e.g. no mode bar).
 */
"use strict";

// Runs in the page. Returns [{ id, what }].
function inPage(opts) {
  const out = [];
  const add = (id, what) => out.push({ id, what });
  const skip = new Set(opts.skip || []);
  const px = (v) => parseFloat(v) || 0;
  const near = (a, b, tol) => Math.abs(a - b) <= tol;
  const visible = (e) => {
    if (!e || !e.isConnected) return false;
    const r = e.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return false;
    for (let x = e; x && x.nodeType === 1; x = x.parentElement) {
      const cs = getComputedStyle(x);
      if (cs.display === "none" || cs.visibility === "hidden" || cs.opacity === "0") return false;
    }
    return true;
  };
  const name = (e) => {
    let s = e.tagName.toLowerCase();
    if (e.id) s += "#" + e.id;
    const cls = (e.getAttribute("class") || "").trim().split(/\s+/).filter(Boolean).slice(0, 3);
    if (cls.length) s += "." + cls.join(".");
    const t = (e.textContent || e.value || "").trim().replace(/\s+/g, " ").slice(0, 30);
    return t ? `${s} "${t}"` : s;
  };
  const rgb = (hex) => {
    const n = parseInt(hex.slice(1), 16);
    return `rgb(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255})`;
  };

  const header = document.querySelector("body > header") || document.querySelector("header");
  const hr = header && header.getBoundingClientRect();
  if (!skip.has("titlebar")) {
    if (!header) add("titlebar", "no title bar (body > header)");
    else if (Math.min(innerWidth, screen.width || innerWidth) > 600 && !near(hr.height, 54, 2)) add("titlebar", `the title bar is ${hr.height.toFixed(1)} px high, not 54 ± 2`);
  }

  if (!skip.has("switch")) {
    const bar = document.querySelector(".drive-bar");
    const first = bar && [...bar.children].find(visible);
    if (!bar) add("switch", "no mode bar (.drive-bar)");
    else if (!first || !first.matches("label.mode3d")) {
      add("switch", `the mode bar's first item is ${first ? name(first) : "nothing"}, not label.mode3d (the 3D MODE switch)`);
    } else if (header) {
      const gap = first.getBoundingClientRect().top - hr.bottom;
      if (gap < 0 || gap > 12) add("switch", `the 3D MODE switch is ${gap.toFixed(1)} px under the title bar, not 0-12`);
    }
  }

  if (!skip.has("tabs")) {
    for (const e of document.querySelectorAll(".preview-tab")) {
      if (visible(e) && /^\s*[23]D\s*$/i.test(e.textContent)) add("tabs", `a 2D/3D tab: ${name(e)} (use the 3D MODE switch)`);
    }
  }

  const FIELD = 'input:not([type]), input[type="text"], input[type="number"], input[type="email"], input[type="search"], select, textarea';
  if (!skip.has("default-look")) {
    for (const e of document.querySelectorAll(`button, ${FIELD}`)) {
      if (!visible(e)) continue;
      const cs = getComputedStyle(e);
      const sides = ["Top", "Right", "Bottom", "Left"];
      const ua = sides.some((s) => /^(outset|inset)$/.test(cs[`border${s}Style`]) && px(cs[`border${s}Width`]) >= 2);
      const fs = px(cs.fontSize);
      if (ua) add("default-look", `${name(e)} has the browser's own ${cs.borderTopStyle} border`);
      else if (near(fs, 13.333, 0.01) && (e.tagName !== "BUTTON" || (e.textContent || "").trim())) add("default-look", `${name(e)} has the browser's own 13.33 px text`);
    }
  }

  if (!skip.has("autofix")) {
    for (const e of document.querySelectorAll(".cct-autofix-btn")) {
      if (!visible(e) || e.closest(".invalid-panel")) continue;
      const cs = getComputedStyle(e);
      const bad = [];
      if (cs.backgroundColor !== rgb("#b91c1c")) bad.push(`background ${cs.backgroundColor}`);
      if (px(cs.fontSize) !== 12) bad.push(`${cs.fontSize} text`);
      if (String(cs.fontWeight) !== "600") bad.push(`weight ${cs.fontWeight}`);
      if (bad.length) add("autofix", `${name(e)}: ${bad.join(", ")} (the standard: #b91c1c, 12 px, 600)`);
    }
  }

  const cardFields = [...document.querySelectorAll('.card input[type="number"], .card input[type="text"], .card select')].filter(visible);
  if (!skip.has("fields")) {
    for (const e of cardFields) {
      const cs = getComputedStyle(e);
      const bad = [];
      if (px(cs.fontSize) !== 13) bad.push(`${cs.fontSize} text`);
      if (px(cs.borderTopWidth) !== 1 || cs.borderTopColor !== rgb("#c8d0db")) bad.push(`border ${cs.borderTopWidth} ${cs.borderTopColor}`);
      if (bad.length) add("fields", `${name(e)}: ${bad.join(", ")} (the standard: 13 px, 1 px #c8d0db)`);
    }
  }
  if (!skip.has("labels")) {
    for (const e of cardFields) {
      const lab = (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`)) || e.closest("label");
      if (!lab || !visible(lab) || lab.contains(e)) continue;   // a label that wraps its field is an inline toggle
      const cs = getComputedStyle(lab);
      const bad = [];
      if (px(cs.fontSize) !== 12) bad.push(`${cs.fontSize} text`);
      if (String(cs.fontWeight) !== "500") bad.push(`weight ${cs.fontWeight}`);
      const paired = lab.parentElement && lab.parentElement.matches(".cct-pair, .cct-pair-row")
                     && lab.parentElement.contains(e);   // the owner's "pairs a": beside its box, only here
      if (!paired && lab.getBoundingClientRect().bottom > e.getBoundingClientRect().top + 1) bad.push("not above its box");
      if (bad.length) add("labels", `${name(lab)} for ${name(e)}: ${bad.join(", ")} (the standard: 12 px 500, above)`);
    }
  }

  const sheets = [...document.styleSheets].filter((s) => s.href && new URL(s.href).origin === location.origin);
  const shared = (s) => /\/static\/cct\/cct_(theme|layout)\.css$/.test(new URL(s.href).pathname);
  const sharedNames = new Set(["cct_theme.css", "cct_layout.css"]);
  const fileOf = (s) => new URL(s.href).pathname.split("/").pop();
  if (!skip.has("css-order")) {
    const ours = (s) => /\/static\/cct\/[^/]+\.css$/.test(new URL(s.href).pathname);   // cct_common's
    const order = sheets.map((s) => (shared(s) ? fileOf(s) : ours(s) ? "cct" : "app"));
    const t = order.indexOf("cct_theme.css"), l = order.indexOf("cct_layout.css");
    const firstApp = order.findIndex((x) => x === "app");
    const lastShared = Math.max(t, l);
    if (t < 0 || l < 0) add("css-order", `the page doesn't load ${t < 0 ? "cct_theme.css" : "cct_layout.css"}`);
    else if (!(t < l)) add("css-order", "cct_layout.css loads before cct_theme.css");
    else if (firstApp >= 0 && firstApp < lastShared) {
      add("css-order", `the app's ${sheets[firstApp].href.split("/").pop()} loads before the shared sheets`);
    }
  }

  if (!skip.has("override")) {
    const norm = (t) => t.replace(/\s+/g, " ").replace(/\s*([,>+~])\s*/g, "$1").trim();
    const walk = (rules, media, fn) => {
      for (const r of rules) {
        if (r.type === 1) fn(r, media);
        else if (r.cssRules && r.media) walk(r.cssRules, media + "@" + r.media.mediaText, fn);
      }
    };
    const have = new Set();
    for (const s of sheets.filter(shared)) {
      try { walk(s.cssRules, "", (r, m) => r.selectorText.split(",").forEach((sel) => have.add(m + "|" + norm(sel)))); }
      catch (e) { add("override", `can't read ${fileOf(s)}: ${e.message}`); }
    }
    for (const s of sheets.filter((x) => !shared(x) && !sharedNames.has(fileOf(x))
                                   && !/\/static\/cct\/[^/]+\.css$/.test(new URL(x.href).pathname))) {
      let rules;
      try { rules = s.cssRules; } catch (e) { add("override", `can't read ${fileOf(s)}: ${e.message}`); continue; }
      walk(rules, "", (r, m) => {
        const hit = r.selectorText.split(",").map(norm).filter((sel) => have.has(m + "|" + sel));
        if (hit.length) add("override", `${fileOf(s)} restates the shared ${hit.join(", ")}${m ? " (" + m.slice(1) + ")" : ""}`);
      });
    }
  }

  if (opts.phone && !skip.has("phone")) {
    const screenW = Math.min(innerWidth, screen.width || innerWidth);
    const vp = document.querySelector('meta[name="viewport"]');
    if (!vp || !/width\s*=\s*device-width/i.test(vp.content || "")) {
      add("phone", 'no <meta name="viewport" content="width=device-width, ...">: a phone lays the page out wide and shrinks it');
    }
    const w = document.documentElement.scrollWidth;
    if (w > screenW + 1) add("phone", `the page is ${w} px wide on a ${screenW} px screen`);
  }
  return out;
}

/** Run the check on a cdp.js page. { findings, allowed: [{ id, what, why }] }. */
async function formatCheck(page, opts = {}) {
  const pageOpts = { skip: opts.skip || [], phone: !!opts.phone };
  const all = await page.evaluate(`(${inPage.toString()})(${JSON.stringify(pageOpts)})`);
  if (!Array.isArray(all)) throw new Error(`format check: the page answered ${JSON.stringify(all)}`);
  const allow = opts.allow || {};
  const findings = all.filter((f) => !allow[f.id]);
  const allowed = all.filter((f) => allow[f.id]).map((f) => ({ ...f, why: allow[f.id] }));
  return { findings, allowed };
}

/** Lines to print: each finding, each allowed one with its reason. */
function formatLines(res) {
  return [
    ...res.findings.map((f) => `  FORMAT ${f.id}: ${f.what}`),
    ...res.allowed.map((f) => `  ALLOWED ${f.id} (${f.why}): ${f.what}`),
  ];
}

module.exports = { formatCheck, formatLines, inPage };

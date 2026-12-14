// CheapCADTools cookie consent: the ONE source for the website and the web tools.
// cct_common copies this file verbatim to static/cct/cct_consent.js. Change it here first.
// (Owner: "cookies all rec", 2026-12-13. Plan: CCT_WebSite/drafts/cookie-consent-plan.md.)
//
// - Choice cookie cct_consent = "v=1&analytics=granted" | "v=1&analytics=denied",
//   Domain=cheapcadtools.com, Path=/, SameSite=Lax, Secure, 180 days.
//   No cookie or another v = not asked = no analytics, and the banner shows.
// - Analytics loads only on "granted": this file calls window.cctAnalyticsLoad(), which
//   the page defines (the website in base.html, the tools in cct_common's tag).
//   Nothing from Google loads before that (consent mode "basic").
// - "No thanks" (or withdrawing later) deletes the _ga cookies and tells a loaded tag to stop.
// - window.CCTConsent = {state(), grant(), deny(), open(), onChange(fn)};
//   state() is "granted", "denied" or "unset".
// - Any element with data-cookie-settings reopens the banner ("Cookie settings").
(function () {
  'use strict';
  var NAME = 'cct_consent', V = '1', DAYS = 180;
  var TEXT = 'We’d like to use Google Analytics cookies, and a cookie that notes which link brought you, ' +
             'to see how people use our website and tools. They stay off unless you allow them.';
  var live = /(^|\.)cheapcadtools\.com$/.test(location.hostname);
  var listeners = [];

  function read() {
    var m = document.cookie.match(/(?:^|;\s*)cct_consent=([^;]*)/);
    if (!m) return 'unset';
    var v = {}, parts = decodeURIComponent(m[1]).split('&');
    for (var i = 0; i < parts.length; i++) { var kv = parts[i].split('='); v[kv[0]] = kv[1]; }
    if (v.v !== V) return 'unset';
    return v.analytics === 'granted' ? 'granted' : v.analytics === 'denied' ? 'denied' : 'unset';
  }

  function cookie(name, value, maxAge, domain) {
    var c = name + '=' + value + '; Max-Age=' + maxAge + '; Path=/; SameSite=Lax';
    if (domain) c += '; Domain=' + domain;
    if (location.protocol === 'https:') c += '; Secure';
    document.cookie = c;
  }

  function write(state) {
    cookie(NAME, 'v=' + V + '&analytics=' + state, DAYS * 86400, live ? 'cheapcadtools.com' : '');
  }

  function dropGa() {
    var names = document.cookie.split(';').map(function (c) { return c.split('=')[0].trim(); })
      .filter(function (n) { return n === '_ga' || n.indexOf('_ga_') === 0; });
    names.forEach(function (n) {
      cookie(n, '', 0, '');
      if (live) { cookie(n, '', 0, 'cheapcadtools.com'); cookie(n, '', 0, '.' + location.hostname); }
    });
  }

  function load() {
    try { if (typeof window.cctAnalyticsLoad === 'function') window.cctAnalyticsLoad(); } catch (e) { /* optional */ }
  }

  function changed(state) {
    for (var i = 0; i < listeners.length; i++) { try { listeners[i](state); } catch (e) { /* a listener's own problem */ } }
  }

  var bar;
  function css() {
    if (document.getElementById('cct-consent-style')) return;
    var s = document.createElement('style');
    s.id = 'cct-consent-style';
    s.textContent =
      '.cct-consent{position:fixed;left:0;right:0;bottom:0;z-index:2147483000;background:#111316;color:#e9ebee;' +
      'border-top:1px solid rgba(255,255,255,.12);box-shadow:0 -6px 24px rgba(0,0,0,.25);font:15px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}' +
      '.cct-consent[hidden]{display:none}' +
      '.cct-consent-in{max-width:72rem;margin:0 auto;padding:.9rem 1.25rem;display:flex;gap:1rem 1.5rem;align-items:center;flex-wrap:wrap}' +
      '.cct-consent p{margin:0;flex:1 1 28rem}' +
      '.cct-consent a{color:#fff;text-decoration:underline}' +
      '.cct-consent-btns{display:flex;gap:.6rem;flex:0 0 auto}' +
      '.cct-consent button{font:600 15px/1 Inter,system-ui,sans-serif;padding:.7rem 1.1rem;min-width:9.5rem;border-radius:6px;cursor:pointer;' +
      'background:#262a31;color:#fff;border:1px solid rgba(255,255,255,.35)}' +
      '.cct-consent button:hover{background:#333842}' +
      '.cct-consent button:focus-visible{outline:2px solid #fff;outline-offset:2px}' +
      '@media (max-width:600px){.cct-consent-btns{width:100%}.cct-consent button{flex:1;min-width:0}}';
    document.head.appendChild(s);
  }

  function show() {
    css();
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'cct-consent';
      bar.setAttribute('role', 'region');
      bar.setAttribute('aria-label', 'Cookie choice');
      bar.innerHTML = '<div class="cct-consent-in"><p></p><div class="cct-consent-btns">' +
        '<button type="button" data-consent="granted">Allow analytics</button>' +
        '<button type="button" data-consent="denied">No thanks</button></div></div>';
      var p = bar.querySelector('p');
      p.appendChild(document.createTextNode(TEXT + ' '));
      var a = document.createElement('a');
      a.href = '/privacy-policy/'; a.textContent = 'Privacy policy';
      p.appendChild(a);
      bar.addEventListener('click', function (ev) {
        var b = ev.target.closest && ev.target.closest('button[data-consent]');
        if (!b) return;
        if (b.getAttribute('data-consent') === 'granted') api.grant(); else api.deny();
      });
      document.body.appendChild(bar);
    }
    bar.hidden = false;
  }

  function hide() { if (bar) bar.hidden = true; }

  var api = {
    state: read,
    grant: function () { write('granted'); hide(); load(); changed('granted'); },
    deny: function () {
      var was = read();
      write('denied'); dropGa(); hide();
      if (was === 'granted' && typeof window.gtag === 'function') {
        try { window.gtag('consent', 'update', { analytics_storage: 'denied' }); } catch (e) { /* optional */ }
      }
      changed('denied');
    },
    open: show,
    onChange: function (fn) { if (typeof fn === 'function') listeners.push(fn); }
  };
  window.CCTConsent = api;

  document.addEventListener('click', function (ev) {
    var t = ev.target.closest && ev.target.closest('[data-cookie-settings]');
    if (!t) return;
    ev.preventDefault();
    show();
  });

  function start() {
    var s = read();
    if (s === 'granted') load();
    else if (s === 'unset') show();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();

/* cct_files.js — a CCT app's files in a folder on the customer's PC
 * (cct_common 0.94.0; the owner's "two storage options", 2026-12-07, Q1 a:
 * a folder the customer picks, suggested as Documents\CCT\<the app's folder>,
 * with download and file-open where the browser can't; Q5 a: one module and
 * one set of words for every app). Inert until an app adopts it.
 *
 *   const files = CCTFiles.folder({
 *     app: "ebox",                          // the remembered folder's key, one per app
 *     ext: ".ebox",                         // what Save writes; ext: [".ebox", ".cctpcb"] lists both
 *     folder: "My Enclosures",              // made inside Documents\CCT
 *     things: "enclosures",                 // the words' plural ("Choose where your enclosures are saved")
 *     mime: "application/zip",
 *   });
 *   files.supported                         // false: Firefox, Safari (download and file-open)
 *   await files.state()                     // "fallback" | "none" (no folder yet) | "ask" (allow again) | "ready"
 *   await files.save(name, blob)            // the whole Save, asked in the page: {saved, name, folder, downloaded}
 *   await files.list()                      // [{name, size, modified}], newest first
 *   await files.read(name)                  // a File
 *   await files.openFile()                  // the file picker (every browser): a File, or null
 *   await files.choose()  files.allow()  files.forget()  files.folderName()
 *   await files.write(name, blob, { replace })   // {saved: true} or {exists: true}, never asked
 *   CCTFiles.safeName("My box / v2", ".ebox")    // "My box _ v2.ebox"
 *
 * Where it goes (the File System Access API, Chrome and Edge):
 * - choose() opens the folder picker in Documents. Chrome won't hand a page
 *   the Documents folder itself (nor the home folder, Desktop or Downloads),
 *   only folders inside it, so the words ask the customer to make a CCT folder
 *   there ("New folder") and choose it. A folder named CCT gets the app's
 *   folder made inside it; one named Documents (where a browser allows it)
 *   gets CCT\<folder>; any other is used as chosen, by its name.
 * - The folder's handle is kept in IndexedDB ("cct-files", by app). After a
 *   browser restart Chrome asks again: state() says "ask" and allow(), from a
 *   click, asks; save() does it in the page with one button.
 * - write() saves in place through createWritable (the browser writes a
 *   temporary file and swaps it in on close). A file already there is never
 *   replaced unasked: save() asks in the page (never confirm()), write()
 *   answers {exists: true}.
 * - A folder that was deleted or moved: forgotten, and the next save asks
 *   again ("gone").
 * - Firefox, Safari: save() downloads the file to the browser's download
 *   folder (FALLBACK_NOTE says so once, where the app shows it), and
 *   openFile() takes one from the file picker.
 *
 * Files are checked by the server's reader (cct_common.project_file), not
 * here: listing goes by extension, and every open checks the manifest.
 *
 * TEXTS are the words, one set for every app: built with my recommendations,
 * approved by the owner ("approve the 0.94.0 wording", 2026-12-08).
 * {things}, {folder}, {name} are filled in.
 */
(function (root) {
  'use strict';

  const TEXTS = Object.freeze({
    choose_title: 'Choose where your {things} are saved',
    choose_text: 'We suggest Documents\\CCT\\{folder}. In the window that opens, go to Documents, make a ' +
                 'folder named CCT ("New folder") and choose it: we\'ll make {folder} inside it.',
    choose_button: 'Choose folder',
    allow_title: 'Allow this page to use {folder}',
    allow_text: 'Your browser asks again after it restarts. Allow it to save and open your {things} in {folder}.',
    allow_button: 'Allow',
    gone_text: '{folder} can\'t be found any more. Choose where your {things} are saved.',
    replace_title: 'Replace {name}?',
    replace_text: '{name} is already in {folder}. Replace it with this one?',
    replace_button: 'Replace',
    cancel_button: 'Cancel',
    fallback_note: 'This browser can\'t save into a folder you choose: Save downloads the file, and Open takes ' +
                   'one from your computer. Chrome and Edge can save into a folder.',
  });
  const DB = 'cct-files', STORE = 'folders';
  const BAD = /[\\/:*?"<>|\u0000-\u001f]/g;             // replaced in safeName
  const UNSAFE = /[\\/:*?"<>|\u0000-\u001f]/;           // refused in a name given
  const NAME_MAX = 120;

  function words(key, vars) {
    return TEXTS[key].replace(/\{(\w+)\}/g, (m, k) => (vars && vars[k] !== undefined ? String(vars[k]) : m));
  }

  // A plain file name from a design's name: no path, no characters Windows refuses.
  function safeName(stem, ext) {
    let s = String(stem == null ? '' : stem).replace(/\s+/g, ' ').replace(BAD, '_').trim().replace(/^[.\s]+|[.\s]+$/g, '');
    if (/^(con|prn|aux|nul|com\d|lpt\d)$/i.test(s)) s = '_' + s;
    s = s.slice(0, NAME_MAX).trim() || 'design';
    return ext && !s.toLowerCase().endsWith(ext.toLowerCase()) ? s + ext : s;
  }

  function plainName(name, exts) {
    return typeof name === 'string' && name.length <= NAME_MAX + 16 && !UNSAFE.test(name) && !/^[.\s]|[.\s]$/.test(name)
      && exts.some(e => name.toLowerCase().endsWith(e) && name.length > e.length);
  }

  function failure(code, message) {
    const e = new Error(message);
    e.code = code;
    return e;
  }

  // ── the remembered folder, in IndexedDB (a handle isn't JSON) ─────────────
  function kv(env) {
    function store(mode) {
      return new Promise((resolve, reject) => {
        const open = env.indexedDB.open(DB, 1);
        open.onupgradeneeded = () => open.result.createObjectStore(STORE);
        open.onerror = () => reject(open.error);
        open.onsuccess = () => resolve(open.result.transaction(STORE, mode).objectStore(STORE));
      });
    }
    const req = r => new Promise(resolve => { r.onsuccess = () => resolve(r.result); r.onerror = () => resolve(null); });
    return {
      async get(k) { try { return (await req((await store('readonly')).get(k))) || null; } catch (e) { return null; } },
      async put(k, v) { try { await req((await store('readwrite')).put(v, k)); } catch (e) { /* a convenience */ } },
      async del(k) { try { await req((await store('readwrite')).delete(k)); } catch (e) { /* nothing kept */ } },
    };
  }

  // ── the in-page ask (never confirm()) ─────────────────────────────────────
  function asker(env) {
    return function ask({ title, text, buttons }) {
      const doc = env.document;
      return new Promise(resolve => {
        const el = (tag, cls, txt) => {
          const e = doc.createElement(tag);
          if (cls) e.className = cls;
          if (txt !== undefined) e.textContent = txt;
          return e;
        };
        const overlay = el('div', 'cct-dialog-overlay');
        const box = el('div', 'cct-dialog cct-files-dialog');
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        if (title) box.append(el('h3', 'cct-dialog-title', title));
        box.append(el('p', 'cct-dialog-text', text));
        const row = el('div', 'cct-dialog-buttons');
        const close = value => {
          doc.removeEventListener('keydown', onKey);
          overlay.remove();
          resolve(value);
        };
        const onKey = e => { if (e.key === 'Escape') close(null); };
        let first = null;
        for (const b of buttons) {
          const btn = el('button', 'cct-btn' + (b.primary ? ' cct-btn-primary' : ''), b.label);
          btn.type = 'button';
          btn.addEventListener('click', () => close(b.value));
          row.append(btn);
          if (b.primary) first = btn;
        }
        box.append(row);
        overlay.append(box);
        doc.addEventListener('keydown', onKey);
        doc.body.append(overlay);
        if (first && first.focus) first.focus();
      });
    };
  }

  function folder(opts) {
    const o = opts || {};
    const env = o.env || root;
    if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(o.app || '')) throw new Error('CCTFiles.folder: app is the app\'s id');
    const exts = (Array.isArray(o.ext) ? o.ext : [o.ext]).map(e => String(e || '').toLowerCase());
    if (!exts.length || exts.some(e => !/^\.[a-z0-9]{1,12}$/.test(e))) throw new Error('CCTFiles.folder: ext is like ".ebox"');
    const ext = exts[0];
    const own = o.folder || 'My Files';
    const vars = extra => ({ things: o.things || 'files', folder: own, ...(extra || {}) });
    const mime = o.mime || 'application/octet-stream';
    const supported = typeof env.showDirectoryPicker === 'function';
    const store = kv(env);
    const ask = o.ask || asker(env);
    let dir = null;                              // this page's copy of the remembered handle

    async function handle() {
      if (!dir) dir = await store.get(o.app);
      return dir;
    }
    async function state() {
      if (!supported) return 'fallback';
      const d = await handle();
      if (!d) return 'none';
      try {
        return (await d.queryPermission({ mode: 'readwrite' })) === 'granted' ? 'ready' : 'ask';
      } catch (e) {
        return 'ask';
      }
    }
    // The picked folder, made into Documents\CCT\<folder> when it's Documents or CCT.
    async function settle(d) {
      const n = (d.name || '').toLowerCase();
      if (n === 'documents') d = await d.getDirectoryHandle('CCT', { create: true });
      if ((d.name || '').toLowerCase() === 'cct') d = await d.getDirectoryHandle(own, { create: true });
      return d;
    }
    async function choose() {
      if (!supported) throw failure('fallback', 'This browser can\'t save into a folder.');
      let picked;
      try {
        picked = await env.showDirectoryPicker({ id: `cct-${o.app}`, mode: 'readwrite', startIn: 'documents' });
      } catch (e) {
        if (e && e.name === 'AbortError') return null;       // the customer closed the picker
        throw e;
      }
      dir = await settle(picked);
      await store.put(o.app, dir);
      return { name: dir.name };
    }
    async function allow() {
      const d = await handle();
      if (!d) return false;
      try {
        return (await d.requestPermission({ mode: 'readwrite' })) === 'granted';
      } catch (e) {
        return false;
      }
    }
    async function forget() {
      dir = null;
      await store.del(o.app);
    }
    async function folderName() {
      const d = supported ? await handle() : null;
      return d ? d.name : null;
    }
    async function ready() {
      const s = await state();
      if (s !== 'ready') {
        throw failure(s, s === 'fallback' ? 'This browser can\'t save into a folder.'
          : s === 'none' ? 'No folder is chosen yet.' : 'The folder needs allowing again.');
      }
      return dir;
    }
    // A folder deleted or moved since: forgotten, so the next save asks again.
    async function guard(fn) {
      try {
        return await fn();
      } catch (e) {
        if (e && e.name === 'NotFoundError' && !e.file) {
          await forget();
          throw failure('gone', words('gone_text', vars()));
        }
        throw e;
      }
    }
    async function list() {
      const d = await ready();
      return guard(async () => {
        const out = [];
        for await (const [name, h] of d.entries()) {
          if (h.kind !== 'file' || !exts.some(e => name.toLowerCase().endsWith(e))) continue;
          const f = await h.getFile();
          out.push({ name, size: f.size, modified: f.lastModified });
        }
        return out.sort((a, b) => b.modified - a.modified || (a.name < b.name ? -1 : 1));
      });
    }
    async function read(name) {
      if (!plainName(name, exts)) throw failure('name', 'Not a file this page opens.');
      const d = await ready();
      return guard(async () => {
        let h;
        try {
          h = await d.getFileHandle(name);
        } catch (e) {
          if (e && e.name === 'NotFoundError') e.file = true;   // the file, not the folder
          throw e;
        }
        return h.getFile();
      });
    }
    async function write(name, blob, { replace = false } = {}) {
      if (!plainName(name, exts)) throw failure('name', 'Not a file name this page saves.');
      const d = await ready();
      return guard(async () => {
        if (!replace) {
          try {
            await d.getFileHandle(name);
            return { exists: true, name };
          } catch (e) {
            if (!e || (e.name !== 'NotFoundError' && e.name !== 'TypeMismatchError')) throw e;
            if (e.name === 'TypeMismatchError') throw failure('name', `${name} is a folder.`);
          }
        }
        const h = await d.getFileHandle(name, { create: true });
        const w = await h.createWritable();
        try {
          await w.write(blob);
          await w.close();
        } catch (e) {
          try { await w.abort(); } catch (x) { /* already closed */ }
          throw e;
        }
        return { saved: true, name, folder: d.name };
      });
    }
    function download(name, blob) {
      const doc = env.document;
      const a = doc.createElement('a');
      a.href = env.URL.createObjectURL(blob instanceof env.Blob ? blob : new env.Blob([blob], { type: mime }));
      a.download = name;
      a.rel = 'noopener';
      doc.body.append(a);
      a.click();
      a.remove();
      env.setTimeout(() => env.URL.revokeObjectURL(a.href), 1000);
      return { saved: true, name, downloaded: true };
    }
    function openFile() {
      const doc = env.document;
      return new Promise(resolve => {
        const input = doc.createElement('input');
        input.type = 'file';
        input.accept = exts.join(',');
        let done = false;
        const finish = f => { if (!done) { done = true; input.remove(); resolve(f || null); } };
        input.addEventListener('change', () => finish(input.files && input.files[0]));
        input.addEventListener('cancel', () => finish(null));
        input.style.display = 'none';
        doc.body.append(input);
        input.click();
      });
    }
    // The whole Save: a folder chosen or allowed when needed, a file already
    // there replaced only when the customer says so, all asked in the page.
    async function save(name, blob, again) {
      name = safeName(name, ext);
      if (!supported) return download(name, blob);
      let s = await state();
      if (s === 'ask') {
        const go = await ask({ title: words('allow_title', vars()), text: words('allow_text', vars()),
                               buttons: [{ label: words('cancel_button'), value: null },
                                         { label: words('allow_button'), value: 'allow', primary: true }] });
        if (go !== 'allow') return { saved: false, name };
        s = (await allow()) ? 'ready' : 'none';      // refused: choose a folder instead
      }
      if (s === 'none') {
        const go = await ask({ title: words('choose_title', vars()), text: words('choose_text', vars()),
                               buttons: [{ label: words('cancel_button'), value: null },
                                         { label: words('choose_button'), value: 'choose', primary: true }] });
        if (go !== 'choose' || !(await choose())) return { saved: false, name };
      }
      let r;
      try {
        r = await write(name, blob);
      } catch (e) {
        if (e && e.code === 'gone' && !again) return save(name, blob, true);   // asks for a folder again, once
        throw e;
      }
      if (r.exists) {
        const where = await folderName();
        const go = await ask({ title: words('replace_title', { name }), text: words('replace_text', vars({ name, folder: where })),
                               buttons: [{ label: words('cancel_button'), value: null },
                                         { label: words('replace_button'), value: 'replace', primary: true }] });
        if (go !== 'replace') return { saved: false, name };
        r = await write(name, blob, { replace: true });
      }
      return r;
    }

    return {
      supported, state, choose, allow, forget, folderName, list, read, write, save, download, openFile,
      fallbackNote: supported ? null : words('fallback_note'),
    };
  }

  root.CCTFiles = Object.freeze({ folder, safeName, words, TEXTS });
})(typeof window !== 'undefined' ? window : globalThis);

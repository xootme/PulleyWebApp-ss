/* cct_numbers.js — a decimal comma becomes a decimal point in every number
 * field (cct_common 0.96.1).
 *
 * The owner, 2026-12-12: "ux pulley rec" (UXReview's 2026-12-12 Pulley
 * review, B1, options a and c). Chrome's <input type="number"> drops a typed
 * comma before any page script sees it: "5,5" became a 55 mm bore, "4,5" in
 * became 45 in, "1.234,5" became 1.2345, and a second point is dropped too
 * ("1.2.5" became 1.25), all without a word. So the keystroke itself is
 * handled, on every input[type=number] and input[inputmode=decimal] of the
 * page, those added later included:
 *
 *   - "," where the field has no decimal point yet types "." instead: the
 *     person sees 5.5, the number the page will use;
 *   - "," or "." where it already has one is refused, and says so
 *     (TEXTS.one_point) beside the field. Nothing is guessed: the field takes
 *     no more typing until the person deletes something, and if they leave
 *     it as it is, it goes back to the value it had before they started;
 *   - a paste follows the same rule: "5,5" goes in as 5.5; "1,234.5" or
 *     "1.234,5" is refused and the field is left as it was.
 *
 * The page's own code is unchanged: it still reads .value, which is now
 * "5.5". The field's own text is read and restored beneath any .value a
 * page has redefined (cct_units.js's bound inch fields report mm). Load it
 * once per page, served by cct_common (shared_static):
 *
 *     <script src="static/cct/cct_numbers.js"></script>
 *
 * The servers read a parameter by the same rule (cct_common.numbers), so an
 * MCP agent that sends "5,5" gets 5.5 too.
 */
(function (root) {
  "use strict";

  // Words the person sees (the owner, 2026-12-12: "b1 words ok, comma always decimal").
  const TEXTS = {
    one_point: "Use one decimal point and no thousands separators, like 1234.5.",
  };

  const FIELDS = 'input[type="number"], input[inputmode="decimal"]';
  const COMMA_DECIMAL = /^\s*[+-]?\d*,\d+\s*$/;        // cct_common.numbers' rule
  const NUMBER_LIKE = /^\s*[+-]?[\d.,]*\d[\d.,]*\s*$/;
  const SEPARATOR = /[.,]/;
  const SEPARATORS = /[.,]/g;
  const before = new WeakMap();                        // field -> its text when focused
  const refused = new WeakSet();                       // fields refusing since their last deletion
  const said = new WeakSet();                          // fields showing TEXTS.one_point (only ours is cleared)

  // A lone decimal comma made a point; anything else unchanged.
  const decimalText = (s) => (typeof s === "string" && COMMA_DECIMAL.test(s) ? s.replace(",", ".") : s);

  const isField = (el) => !!(el && el.matches && el.matches(FIELDS) && !el.readOnly && !el.disabled);

  // The input's own value property, beneath one a page defined on the field.
  function nativeValue(el) {
    const win = el.ownerDocument && el.ownerDocument.defaultView;
    const proto = win && win.HTMLInputElement ? win.HTMLInputElement.prototype : Object.getPrototypeOf(el);
    return Object.getOwnPropertyDescriptor(proto, "value");
  }
  const text = (el) => nativeValue(el).get.call(el);
  const setText = (el, s) => nativeValue(el).set.call(el, s);

  // The field's text outside its selection (a number field has no selection
  // to read: all of it).
  function kept(el) {
    const v = text(el);
    let a = null, b = null;
    try { a = el.selectionStart; b = el.selectionEnd; } catch { /* no selection on this type */ }
    return a === null || b === null ? v : v.slice(0, a) + v.slice(b);
  }

  function say(el) {
    said.add(el);
    el.setCustomValidity(TEXTS.one_point);
    el.reportValidity();
  }

  function unsay(el) {
    if (!said.has(el)) return;
    said.delete(el);
    el.setCustomValidity("");
  }

  function refuse(el) {
    refused.add(el);
    say(el);
  }

  function release(el) {
    refused.delete(el);
    unsay(el);
  }

  function type(el, s, doc) {
    // execCommand keeps it an ordinary edit: undo works and 'input' fires.
    if (doc.execCommand && doc.execCommand("insertText", false, s)) return;
    setText(el, kept(el) + s);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function onKeydown(e) {
    const el = e.target;
    if (e.defaultPrevented || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
    if (!isField(el)) return;
    if (refused.has(el)) {
      if (e.key === "Backspace" || e.key === "Delete") { release(el); return; }
      if (e.key.length === 1) { e.preventDefault(); say(el); }
      return;
    }
    if (e.key !== "," && e.key !== ".") return;
    if (SEPARATOR.test(kept(el))) {
      e.preventDefault();
      refuse(el);
      return;
    }
    if (e.key === ",") {
      e.preventDefault();
      type(el, ".", el.ownerDocument);
    }
  }

  function onPaste(e) {
    const el = e.target;
    if (!isField(el) || !e.clipboardData) return;
    const pasted = e.clipboardData.getData("text");
    if (refused.has(el)) { e.preventDefault(); say(el); return; }
    if (!NUMBER_LIKE.test(pasted)) return;
    const t = decimalText(pasted).trim();
    const points = (t.match(SEPARATORS) || []).length + (kept(el).match(SEPARATORS) || []).length;
    if (points > 1 || t.includes(",")) {
      e.preventDefault();
      say(el);
      return;
    }
    if (t !== pasted) {
      e.preventDefault();
      type(el, t, el.ownerDocument);
    }
  }

  function onFocusin(e) {
    if (isField(e.target)) before.set(e.target, text(e.target));
  }

  // Put back the text the field had when focused; true if it changed.
  function restore(el) {
    if (!before.has(el) || text(el) === before.get(el)) return false;
    setText(el, before.get(el));
    el.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }

  // Leaving a refused field: Chrome's own 'change' comes first, so the old
  // value goes back before the page hears it, and that change carries it.
  function onChange(e) {
    if (isField(e.target) && refused.has(e.target)) restore(e.target);
  }

  function onFocusout(e) {
    const el = e.target;
    if (!isField(el)) return;
    if (refused.has(el)) {
      release(el);
      if (restore(el)) el.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      unsay(el);
    }
    before.delete(el);
  }

  // A paste's refusal (the field kept as it was) lasts until the next edit.
  function onInput(e) {
    if (isField(e.target) && !refused.has(e.target)) unsay(e.target);
  }

  function install(doc) {
    if (!doc || doc._cctNumbers) return false;
    doc._cctNumbers = true;
    doc.addEventListener("keydown", onKeydown, true);
    doc.addEventListener("paste", onPaste, true);
    doc.addEventListener("focusin", onFocusin, true);
    doc.addEventListener("change", onChange, true);
    doc.addEventListener("focusout", onFocusout, true);
    doc.addEventListener("input", onInput, true);
    return true;
  }

  const api = { TEXTS, decimalText, install };
  root.CCTNumbers = api;
  if (root.document) install(root.document);
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

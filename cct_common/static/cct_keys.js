/* cct_keys.js — the standard key a keyed bore starts with, on every CCT app's
 * page (cct_common 0.90.0; the owner, 2026-12-04: "keyway all a").
 *
 * The table is cct_common.keys.ISO773 (ISO 773 / DIN 6885-1; Timing Pulley
 * Generator's "ISO Key" table and Sprocket's, with Machinery's Handbook's r
 * for 30-38 mm, 0.40, and 65-75 mm, 0.60, where they had 0.25 and 0.40):
 * [largest shaft in the row, key width b, hub depth t2, corner radius r], mm,
 * each row "over the previous row's shaft, up to and including its own".
 * tests/test_keys.py checks it against the Python table.
 *
 * The page default is Sprocket's: a keyway follows ISO 773 for the bore
 * until the user types a width or depth; ISO Key puts the standard's back.
 * The hub cut is t2 + r, rounded half up to 0.1 mm (Pulley's ISO Key).
 * Shafts up to 6 mm take the first row's key; none past 130 mm.
 *
 *   const key = CCTKeys.follower({
 *     bore: () => lenMm("bore"),            // mm, or null
 *     get: () => ({ w: lenMm("key_w"), h: lenMm("key_h") }),   // mm, or null
 *     set: (w, h) => { setLen("key_w", w); setLen("key_h", h); },
 *     keyed: () => $("bore_shape").value === "key",
 *   });
 *   bore input / shape change -> key.follow(); info.textContent = key.info();
 *   key width or depth input  -> key.typed();
 *   ISO Key button            -> key.apply();
 *   a design put back (undo, saved, imported) -> key.refresh();
 *
 * The /check warning and its Auto-fix are the server's
 * (cct_common.keys.keyway_off_standard), shown with cct_autofix.js.
 */
(function (root) {
  "use strict";

  const ISO773 = [
    [8, 2, 1.0, 0.16], [10, 3, 1.4, 0.16], [12, 4, 1.8, 0.16], [17, 5, 2.3, 0.25],
    [22, 6, 2.8, 0.25], [30, 8, 3.3, 0.25], [38, 10, 3.3, 0.40], [44, 12, 3.3, 0.40],
    [50, 14, 3.8, 0.40], [58, 16, 4.3, 0.40], [65, 18, 4.4, 0.40], [75, 20, 4.9, 0.60],
    [85, 22, 5.4, 0.60], [95, 25, 5.4, 0.60], [110, 28, 6.4, 0.60], [130, 32, 7.4, 0.60],
  ];
  const FIRST_OVER = 6;

  // The ISO 773 key for a shaft: {w, t2, r, depth, over, upto}, or null past the table.
  function isoKey(bore) {
    bore = Number(bore);
    if (!(bore > 0)) return null;
    let over = FIRST_OVER;
    for (const [upto, w, t2, r] of ISO773) {
      if (bore <= upto) return { w, t2, r, depth: Math.round((t2 + r) * 10) / 10, over, upto };
      over = upto;
    }
    return null;
  }

  // Empty key fields, or the ISO key for the bore.
  function isIso(bore, w, h) {
    if ((w === null || w === undefined) && (h === null || h === undefined)) return true;
    const k = isoKey(bore);
    return !!k && Math.abs(Number(w) - k.w) < 1e-6 && Math.abs(Number(h) - k.depth) < 1e-6;
  }

  // Sprocket's line under the key fields.
  function info(bore, w, h) {
    const k = isoKey(bore);
    if (!k) return "Outside ISO 773's table (shafts up to 130 mm): enter the key yourself.";
    const std = `ISO 773 for a shaft over ${k.over} up to ${k.upto} mm: key ${k.w} mm, `
      + `hub depth t₂ ${k.t2} + r ${k.r} ≈ ${k.depth} mm`;
    return isIso(bore, w, h) ? std : std + " — yours differs; ISO Key puts it back.";
  }

  function follower(o) {
    let auto = true;                       // false: the user's key
    const now = () => { const v = o.get() || {}; return { w: v.w ?? null, h: v.h ?? null }; };
    const api = {
      get auto() { return auto; },
      apply() {
        const k = isoKey(o.bore());
        if (!k) return false;
        o.set(k.w, k.depth);
        auto = true;
        return true;
      },
      follow() {
        if (!auto || (o.keyed && !o.keyed())) return false;
        const { w, h } = now();
        if (!isIso(o.bore(), w, h) || w === null) return api.apply();
        return false;
      },
      typed() { const { w, h } = now(); auto = isIso(o.bore(), w, h); },
      refresh() { const { w, h } = now(); auto = isIso(o.bore(), w, h); },
      info() { const { w, h } = now(); return info(o.bore(), w, h); },
    };
    return api;
  }

  const api = { ISO773, FIRST_OVER, isoKey, isIso, info, follower };
  root.CCTKeys = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);

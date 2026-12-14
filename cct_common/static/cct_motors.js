/* cct_motors.js — the Motor card every rotary CCT app shares (cct_common
 * 0.97.0; the owner, 2026-12-13: "the motor type options will go into
 * common code and be addressable by other rotational mechanisms").
 *
 * The list is cct_common.motors.table(), in cct_motors_data.js (load it
 * first). The card shows the picked motor's source, its torque figures, a
 * stepper's pull-out curve, its face and its shaft; "Edit figures" turns any
 * motor into a Custom one, the figures prefilled and editable (the owner's
 * Q9: figures that aren't the maker's are marked "measure your part"). The
 * server reads a Custom motor with cct_common.motors.custom(). A motor's
 * warning (the owner's words, 0.98.1) shows on the card; an outrunner's
 * Shaft line is the stub past its rotor.
 *
 * 0.98.2 (the owner's D-38): no text section under the motor. A Specs
 * button opens a dialog with the source, the figures, the curve, the face
 * and the motor's note; a Datasheet link opens the maker's own page in a
 * new tab, hidden when there is none. A Custom motor has neither: its
 * figures are in the open editor. card.openSpecs() / card.closeSpecs().
 *
 *   <script src="static/cct/cct_motors_data.js"></script>
 *   <script src="static/cct/cct_motors.js"></script>
 *   const card = CCTMotors.card(el, { value: "17hs19-2004s1", mounted: true });
 *   el.addEventListener("cct-motor-change", (e) => ... e.detail.id, e.detail.motor, e.detail.custom);
 *   card.params()      -> { motor: id }  or  { motor: "custom", motor_custom: "<json>" }
 *   card.set(params)   puts a design's motor back (undo, saved, imported, a link)
 *
 * Options: rows (default CCTMotorsData.rows), value, mounted (list only the
 * motors a mount can be built for), kinds (e.g. ["dc", "stepper"]),
 * custom (default true). Lengths are mm in the model; with CCTUnits loaded
 * they show and are typed in the page's units. The card checks nothing
 * against the load: that is the app's (motor torque × ratio × efficiency).
 *
 * TEXTS are the owner's: "texts ok" (Q5, 2026-12-13).
 */
(function (root) {
  "use strict";

  const TEXTS = {
    title: "Motor",
    motor: "Motor",
    custom: "Custom motor",
    edit: "Edit figures",
    source: "Source:",
    measure: "measure your part",
    not_printed: "not printed by the maker",
    free_speed: "Free speed",
    stall_torque: "Stall torque",
    stall_current: "Stall current",
    free_current: "Free current",
    peak_power: "Peak power",
    holding_torque: "Holding torque",
    rated_current: "Rated current",
    // The owner's "words ok" (2026-12-14).
    rated_torque: "Rated torque",
    rated_speed: "Rated speed",
    rated_voltage: "Rated voltage",
    rated_power: "Rated power",
    curve: "Pull-out torque",
    no_curve: "No pull-out curve published",
    face: "Face",
    shaft: "Shaft",
    pilot: "Pilot",
    pilot_h: "Pilot height",
    holes: "Holes",
    hole_count: "Hole count",
    hole_pitch: "Square side or bolt circle",
    hole_layout: "Hole layout",
    square: "square",
    circle: "circle",
    screw: "Screw",
    shaft_form: "Shaft",
    round: "round",
    dflat: "D flat",
    keyed: "keyed",
    shaft_d: "Shaft diameter",
    shaft_out: "Shaft length out of the face",
    flat: "Across the flat",
    key_w: "Key width",
    kind: "Type",
    dc: "DC (free speed and stall torque)",
    stepper: "Stepper (holding torque)",
    adapter: "Adapter:",
    // 0.98.2 (D-38): the Specs button, the Datasheet link and the dialog's Close.
    specs: "Specs",
    datasheet: "Datasheet",
    close: "Close",
    // A family's label in the list, when it isn't its key, and a second line under it (0.98.2). The
    // owner: "in the motor list use \"FRC DC-Motors (first robotics competition)\" split into 2 lines".
    // A native group label is one line, so the second is a greyed entry that can't be picked (DRAFT:
    // the owner hasn't chosen this over a custom dropdown yet).
    family_FRC: "FRC DC-Motors",
    family_FRC_line2: "(first robotics competition)",
  };
  const FAMILY_ORDER = ["Stepper", "FRC", "Brushed", "Gear motor", "Servo", "BLDC"];

  const doc = () => root.document;
  const U = () => root.CCTUnits || null;
  const fmtLen = (mm) => (mm === null || mm === undefined ? TEXTS.not_printed
    : U() ? U().fmt(mm) : `${Number(Number(mm).toFixed(3))} mm`);
  const fmtNum = (v, unit, digits = 3) => (v === null || v === undefined ? TEXTS.not_printed
    : `${Number(Number(v).toPrecision(digits))} ${unit}`);

  function el(tag, attrs, ...kids) {
    const e = doc().createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "text") e.textContent = v;
      else if (k === "class") e.className = v;
      else e.setAttribute(k, v === true ? "" : String(v));
    }
    for (const k of kids) if (k) e.appendChild(k);
    return e;
  }
  const svgEl = (tag, attrs) => {
    const e = doc().createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, String(v));
    return e;
  };

  // Hole centres, as cct_common.motors.HolePattern.positions().
  function positions(p) {
    if (!p || !p.complete || !p.pitch || !p.count) return null;
    if (p.layout === "square") {
      const h = p.pitch / 2;
      return [[h, h], [-h, h], [-h, -h], [h, -h]].slice(0, p.count);
    }
    if (p.layout === "rect" && p.across) {
      const a = p.pitch / 2, b = p.across / 2;
      return [[a, b], [-a, b], [-a, -b], [a, -b]].slice(0, p.count);
    }
    if (p.layout === "circle" && p.start_deg !== null && p.start_deg !== undefined) {
      const step = p.step_deg || 360 / p.count, r = p.pitch / 2;
      return Array.from({ length: p.count }, (_, i) => {
        const t = (p.start_deg + i * step) * Math.PI / 180;
        return [r * Math.cos(t), r * Math.sin(t)];
      });
    }
    return null;
  }

  // The face, front view: body, pilot, holes. Nothing drawn that isn't known.
  function faceSvg(face) {
    const size = face.body_size || 60;
    const half = size / 2 + 4;
    const s = svgEl("svg", { viewBox: `${-half} ${-half} ${2 * half} ${2 * half}`, width: 140, height: 140,
                             class: "cct-motor-face", role: "img" });
    const g = svgEl("g", { transform: "scale(1,-1)", fill: "none", stroke: "currentColor",
                           "stroke-width": size / 120 });
    if (face.body === "square") g.appendChild(svgEl("rect", { x: -size / 2, y: -size / 2, width: size, height: size }));
    else if (face.body === "round") g.appendChild(svgEl("circle", { r: size / 2 }));
    if (face.pilot_d) g.appendChild(svgEl("circle", { r: face.pilot_d / 2 }));
    for (const p of face.patterns || []) {
      const pts = positions(p);
      const r = (p.hole_d || 3) / 2;
      if (pts) for (const [x, y] of pts) g.appendChild(svgEl("circle", { cx: x, cy: y, r }));
      else if (p.layout === "circle" && p.pitch) {
        g.appendChild(svgEl("circle", { r: p.pitch / 2, "stroke-dasharray": `${size / 40} ${size / 40}` }));
      }
    }
    s.appendChild(g);
    return s;
  }

  // A stepper's pull-out curve: rpm across, N·m up, its points joined.
  function curveSvg(curve) {
    const w = 200, h = 90, pad = 4;
    const maxR = Math.max(...curve.map((p) => p[0])), maxT = Math.max(...curve.map((p) => p[1]));
    const s = svgEl("svg", { viewBox: `0 0 ${w} ${h}`, width: w, height: h, class: "cct-motor-curve", role: "img" });
    const pts = curve.map(([r, t]) => `${pad + (w - 2 * pad) * r / maxR},${h - pad - (h - 2 * pad) * t / maxT}`);
    s.appendChild(svgEl("polyline", { points: pts.join(" "), fill: "none", stroke: "currentColor", "stroke-width": 1.5 }));
    s.appendChild(svgEl("line", { x1: pad, y1: h - pad, x2: w - pad, y2: h - pad, stroke: "currentColor", "stroke-width": 0.5 }));
    return s;
  }

  function figure(dl, label, value) {
    dl.appendChild(el("dt", { text: label }));
    dl.appendChild(el("dd", { text: value }));
  }

  function shaftLine(o) {
    if (!o) return TEXTS.not_printed;
    if (o.type === "RotorFace") return o.stub ? shaftLine(o.stub) : TEXTS.not_printed;
    const bits = [TEXTS[o.form] || o.form];
    if (o.d) bits.push(fmtLen(o.d));
    if (o.form === "dflat" && o.flat) bits.push(`${TEXTS.flat} ${fmtLen(o.flat)}`);
    if (o.form === "keyed" && o.key_w) bits.push(`${TEXTS.key_w} ${fmtLen(o.key_w)}`);
    if (o.spline) bits.push(o.spline.standard || `${o.spline.teeth}T`);
    if (o.out) bits.push(`${TEXTS.shaft_out} ${fmtLen(o.out[0])}`);
    return bits.join(", ");
  }

  // Is any of this motor's geometry not the maker's, or missing?
  const needsMeasure = (m) => !!(m.face && m.face.basis !== "MFR") || !!(m.output && m.output.basis !== "MFR")
    || (m.face && !m.buildable);

  // The edit fields, prefilled from a motor; read back as cct_common.motors.custom()'s JSON.
  function editor(card) {
    const box = el("div", { class: "cct-motor-edit" });
    const f = {};
    const num = (key, label, len) => {
      const input = el("input", { type: "number", step: "any", min: "0", class: len ? "len" : null,
                                  "data-key": key, id: `${card.id}-${key}` });
      f[key] = input;
      box.appendChild(el("label", { for: input.id, text: len ? `${label} ` : label },
                         len ? el("span", { class: "unit-label", text: "mm" }) : null));
      box.appendChild(input);
      input.addEventListener("change", () => card.edited());
      return input;
    };
    const pick = (key, label, opts) => {
      const s = el("select", { "data-key": key, id: `${card.id}-${key}` });
      for (const [v, t] of opts) s.appendChild(el("option", { value: v, text: t }));
      f[key] = s;
      box.appendChild(el("label", { for: s.id, text: label }));
      box.appendChild(s);
      s.addEventListener("change", () => card.edited());
      return s;
    };
    pick("kind", TEXTS.kind, [["dc", TEXTS.dc], ["stepper", TEXTS.stepper]]);
    num("free_rpm", `${TEXTS.free_speed} (rpm)`);
    num("stall_nm", `${TEXTS.stall_torque} (N·m)`);
    num("holding_nm", `${TEXTS.holding_torque} (N·m)`);
    num("pd", TEXTS.pilot, true);
    num("ph", TEXTS.pilot_h, true);
    pick("layout", TEXTS.hole_layout, [["square", TEXTS.square], ["circle", TEXTS.circle]]);
    num("count", TEXTS.hole_count);
    num("pitch", TEXTS.hole_pitch, true);
    const screw = el("input", { type: "text", "data-key": "screw", id: `${card.id}-screw`, maxlength: 8 });
    f.screw = screw;
    box.appendChild(el("label", { for: screw.id, text: TEXTS.screw }));
    box.appendChild(screw);
    screw.addEventListener("change", () => card.edited());
    pick("form", TEXTS.shaft_form, [["round", TEXTS.round], ["dflat", TEXTS.dflat], ["keyed", TEXTS.keyed]]);
    num("d", TEXTS.shaft_d, true);
    num("out", TEXTS.shaft_out, true);
    num("flat", TEXTS.flat, true);
    num("key_w", TEXTS.key_w, true);
    return { box, f };
  }

  const getMm = (input) => {
    if (input.value === "") return null;
    const v = Number(U() && input.classList.contains("len") ? U().lenMm(input) : input.value);
    return Number.isFinite(v) ? v : null;
  };
  const setMm = (input, mm) => {
    if (mm === null || mm === undefined) { input.value = ""; return; }
    if (U() && input.classList.contains("len")) U().setLen(input, mm);
    else input.value = String(mm);
  };

  let serial = 0;

  function card(host, opts = {}) {
    const rows = (opts.rows || (root.CCTMotorsData && root.CCTMotorsData.rows) || [])
      .filter((r) => (!opts.kinds || opts.kinds.includes(r.kind)) && (!opts.mounted || r.mounted));
    const byId = new Map(rows.map((r) => [r.id, r]));
    const self = { id: `cct-motor-${++serial}` };
    let custom = null;                       // custom() JSON, when the person edited the figures
    let listed = null;                       // the listed motor the figures started from

    const select = el("select", { id: `${self.id}-pick`, class: "cct-motor-pick" });
    const families = [...new Set(rows.map((r) => r.family))]
      .sort((a, b) => (FAMILY_ORDER.indexOf(a) + 99) % 99 - (FAMILY_ORDER.indexOf(b) + 99) % 99);
    for (const fam of families) {
      const g = el("optgroup", { label: TEXTS[`family_${fam}`] || fam, "data-family": fam });
      const line2 = TEXTS[`family_${fam}_line2`];
      if (line2) g.appendChild(el("option", { value: "", disabled: true, class: "cct-motor-family-line2", text: line2 }));
      for (const r of rows.filter((x) => x.family === fam)) g.appendChild(el("option", { value: r.id, text: r.name }));
      select.appendChild(g);
    }
    if (opts.custom !== false) select.appendChild(el("option", { value: "custom", text: TEXTS.custom }));

    const source = el("p", { class: "cct-motor-source" });
    const warning = el("p", { class: "cct-motor-warning", role: "note", hidden: true });
    const measure = el("p", { class: "cct-motor-measure", text: TEXTS.measure, hidden: true });
    const figures = el("dl", { class: "cct-motor-figures" });
    const pictures = el("div", { class: "cct-motor-pictures" });
    const { box, f } = editor(self);
    const details = el("details", { class: "cct-motor-details" }, el("summary", { text: TEXTS.edit }), box);
    host.appendChild(el("label", { for: select.id, text: TEXTS.motor }));
    host.appendChild(select);
    const specsBtn = el("button", { type: "button", class: "cct-motor-specs-btn", text: TEXTS.specs,
                                    "aria-haspopup": "dialog" });
    const sheet = el("a", { class: "cct-motor-datasheet", text: TEXTS.datasheet, target: "_blank",
                            rel: "noopener noreferrer", hidden: true });
    const actions = el("div", { class: "cct-motor-actions" }, specsBtn, sheet);
    const title = el("h2", { id: `${self.id}-specs-title`, class: "cct-motor-specs-title" });
    const note = el("p", { class: "cct-motor-note", hidden: true });
    const closeBtn = el("button", { type: "button", class: "cct-motor-specs-close", text: TEXTS.close });
    const dialog = el("dialog", { class: "cct-motor-specs", "aria-labelledby": title.id },
                      title, source, figures, pictures, note, closeBtn);
    host.append(actions, warning, measure, details, dialog);

    function openSpecs() {
      if (!current() || dialog.open) return;
      if (dialog.showModal) dialog.showModal(); else dialog.setAttribute("open", "");
    }
    function closeSpecs() {
      if (!dialog.open) return;
      if (dialog.close) dialog.close(); else dialog.removeAttribute("open");
    }
    specsBtn.addEventListener("click", openSpecs);
    closeBtn.addEventListener("click", closeSpecs);
    dialog.addEventListener("click", (e) => {      // a click on the backdrop, outside the box
      const r = dialog.getBoundingClientRect();
      if (e.target === dialog && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) {
        closeSpecs();
      }
    });
    self.openSpecs = openSpecs;
    self.closeSpecs = closeSpecs;

    const current = () => (select.value === "custom" ? null : byId.get(select.value) || null);

    function overlay(c) {                    // a Custom motor's own figures over the fields
      if (!c) return;
      f.kind.value = c.kind === "stepper" ? "stepper" : "dc";
      for (const k of ["free_rpm", "stall_nm", "holding_nm"]) if (k in c) setMm(f[k], c[k]);
      const face = c.face || {}, p = (face.p || [])[0];
      if ("pd" in face) setMm(f.pd, face.pd);
      if ("ph" in face) setMm(f.ph, face.ph);
      if (p) {
        f.screw.value = p[0] || "";
        setMm(f.count, p[1]);
        f.layout.value = p[2] === "circle" ? "circle" : "square";
        setMm(f.pitch, p[3]);
      }
      const o = c.shaft;
      if (o) {
        f.form.value = ["round", "dflat", "keyed"].includes(o.form) ? o.form : "round";
        setMm(f.d, o.d); setMm(f.out, o.out); setMm(f.flat, o.flat); setMm(f.key_w, o.key_w);
      }
    }

    function fill(m) {                       // the edit fields from a listed motor (or blanks)
      const face = (m && m.face) || {}, o = (m && m.output) || {}, p = (face.patterns || [])[0] || {};
      f.kind.value = m && m.kind === "stepper" ? "stepper" : "dc";
      setMm(f.free_rpm, m ? m.free_rpm : null);
      setMm(f.stall_nm, m ? m.stall_nm : null);
      setMm(f.holding_nm, m ? m.holding_nm : null);
      setMm(f.pd, face.pilot_d); setMm(f.ph, face.pilot_h);
      f.layout.value = p.layout === "circle" ? "circle" : "square";
      setMm(f.count, p.count); setMm(f.pitch, p.pitch);
      f.screw.value = p.screw || "";
      f.form.value = ["round", "dflat", "keyed"].includes(o.form) ? o.form : "round";
      setMm(f.d, o.d); setMm(f.out, o.out ? o.out[0] : null);
      setMm(f.flat, o.flat); setMm(f.key_w, o.key_w);
    }

    function read() {                        // the edit fields as custom() JSON
      const kind = f.kind.value;
      const out = { kind, based_on: listed };
      if (kind === "dc") { out.free_rpm = getMm(f.free_rpm); out.stall_nm = getMm(f.stall_nm); }
      else out.holding_nm = getMm(f.holding_nm);
      const count = getMm(f.count);
      out.face = { pd: getMm(f.pd), ph: getMm(f.ph),
                   p: [[f.screw.value.trim() || null, count === null ? null : Math.round(count), f.layout.value,
                        getMm(f.pitch), null, f.layout.value === "circle" ? 0 : null, null, "tapped", null]] };
      out.shaft = { form: f.form.value, d: getMm(f.d), out: getMm(f.out),
                    flat: f.form.value === "dflat" ? getMm(f.flat) : null,
                    key_w: f.form.value === "keyed" ? getMm(f.key_w) : null };
      if (!out.based_on) delete out.based_on;
      return out;
    }

    function show() {
      const m = current();
      figures.textContent = "";
      pictures.textContent = "";
      if (!m) {
        source.textContent = "";
        warning.textContent = "";
        warning.hidden = true;
        actions.hidden = true;
        closeSpecs();
        measure.hidden = false;
        details.open = true;
        return;
      }
      source.textContent = `${TEXTS.source} ${m.source} (${m.basis})`;
      warning.textContent = m.warning || "";
      warning.hidden = !m.warning;
      actions.hidden = false;
      title.textContent = m.name;
      const url = /^https:\/\//.test(m.datasheet || "") ? m.datasheet : "";
      if (url) sheet.setAttribute("href", url); else sheet.removeAttribute("href");
      sheet.hidden = !url;
      note.textContent = m.note || "";
      note.hidden = !m.note;
      measure.hidden = !needsMeasure(m);
      if (m.kind === "dc") {
        figure(figures, TEXTS.free_speed, fmtNum(m.free_rpm, "rpm", 5));
        figure(figures, TEXTS.stall_torque, fmtNum(m.stall_nm, "N·m", 4));
        figure(figures, TEXTS.stall_current, fmtNum(m.stall_a, "A", 4));
        figure(figures, TEXTS.free_current, fmtNum(m.free_a, "A"));
        figure(figures, TEXTS.peak_power, fmtNum(m.peak_power_w, "W", 4));
      } else if (m.kind === "stepper") {
        figure(figures, TEXTS.holding_torque, fmtNum(m.holding_nm, "N·m"));
        figure(figures, TEXTS.rated_current, fmtNum(m.rated_a, "A"));
        if (m.curve && m.curve.length) {
          figure(figures, TEXTS.curve, m.conditions);
          pictures.appendChild(curveSvg(m.curve));
        } else figure(figures, TEXTS.curve, TEXTS.no_curve);
      } else if (m.kind === "bldc" && m.rated_nm !== null && m.rated_nm !== undefined) {
        figure(figures, TEXTS.rated_torque, fmtNum(m.rated_nm, "N·m"));
        figure(figures, TEXTS.rated_speed, fmtNum(m.rated_rpm, "rpm", 4));
        if (m.volts !== null && m.volts !== undefined) figure(figures, TEXTS.rated_voltage, fmtNum(m.volts, "V"));
        if (m.cont_a !== null && m.cont_a !== undefined) figure(figures, TEXTS.rated_current, fmtNum(m.cont_a, "A"));
        figure(figures, TEXTS.rated_power, fmtNum(m.rated_w, "W"));
      }
      if (m.face) {
        const p = (m.face.patterns || [])[0];
        figure(figures, TEXTS.face, `${TEXTS.pilot} ${fmtLen(m.face.pilot_d)}`
          + (p ? `; ${TEXTS.holes} ${p.count || "?"} × ${p.screw || "?"}` : ""));
        pictures.appendChild(faceSvg(m.face));
      }
      figure(figures, TEXTS.shaft, m.output ? shaftLine(m.output) : (m.shaft || TEXTS.not_printed));
      if (m.output && m.output.adapters && m.output.adapters.length) {
        figure(figures, TEXTS.adapter, m.output.adapters.join("; "));
      }
    }

    function fire() {
      host.dispatchEvent(new CustomEvent("cct-motor-change", { bubbles: true,
        detail: { id: select.value, motor: current(), custom } }));
    }

    self.edited = () => {
      custom = read();
      if (select.value !== "custom") select.value = "custom";
      show();
      fire();
    };
    self.value = () => select.value;
    self.motor = () => current();
    self.custom = () => custom;
    self.params = () => (select.value === "custom" && custom
      ? { motor: "custom", motor_custom: JSON.stringify(custom) } : { motor: select.value });
    self.set = (params) => {
      const id = params && params.motor;
      if (id === "custom" && params.motor_custom) {
        try { custom = JSON.parse(params.motor_custom); } catch (e) { custom = null; }
        if (!custom || typeof custom !== "object") custom = null;
        listed = custom && byId.has(custom.based_on) ? custom.based_on : null;
        select.value = "custom";
        fill(listed ? byId.get(listed) : null);
        overlay(custom);
      } else if (byId.has(id)) {
        custom = null;
        listed = id;
        select.value = id;
        fill(byId.get(id));
      } else return false;
      show();
      return true;
    };

    select.addEventListener("change", () => {
      if (select.value === "custom") { custom = read(); details.open = true; }
      else { custom = null; listed = select.value; fill(current()); }
      show();
      fire();
    });

    const start = opts.value && byId.has(opts.value) ? opts.value : (rows[0] && rows[0].id);
    if (start) self.set({ motor: start });
    return self;
  }

  root.CCTMotors = { TEXTS, card, positions };
})(typeof window !== "undefined" ? window : globalThis);

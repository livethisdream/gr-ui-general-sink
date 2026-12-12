// Copyright 2026 Neil Rogers. SPDX-License-Identifier: GPL-3.0-or-later
// General Sink web front end: one card per sink, each with its own WebSocket.
// All display state comes from the server's ViewModel (see web_protocol.py);
// this page draws it and sends edits back as commands. The server applies a
// command to the ViewModel, which notifies every viewer (including this one),
// so all browsers and the Qt window stay in sync.
"use strict";

const PREFIX = ["y", "z", "a", "f", "p", "n", "µ", "m", "", "k", "M", "G", "T", "P", "E", "Z", "Y"];
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");
const HIT_PX = 7;                     // how close a pointer must be to grab a line
const TRACE_MODES = [["clear", "Clear/write"], ["average", "Average"],
                     ["max_hold", "Max hold"], ["min_hold", "Min hold"]];
const TRIGGER_MODES = [["free", "Free run"], ["auto", "Auto"], ["normal", "Normal"]];

function siOk(units) {
  const u = (units || "").trim().toLowerCase();
  return !!u && !(u.startsWith("db") || ["deg", "°", "%", "rad", "ppm"].includes(u));
}

// One SI prefix for a whole axis, chosen from its visible range (like pyqtgraph).
function axisScale(units, min, max) {
  if (!siOk(units)) return { f: 1, p: "" };
  const a = Math.max(Math.abs(min), Math.abs(max));
  if (!(a > 0) || !isFinite(a)) return { f: 1, p: "" };
  const m = Math.max(-8, Math.min(8, Math.floor(Math.log10(a) / 3)));
  return { f: Math.pow(1000, m), p: PREFIX[m + 8] };
}

function axisLabel(lbl, sc) {
  const { text, units } = lbl;
  if (!units) return text;
  return siOk(units) ? `${text} (${sc.p}${units})` : `${text} (${units})`;
}

// Same formatting as the server (view_model.si_format / fmt), for values
// shown while a line is being dragged, before the server's readout arrives.
function fmtValue(v, units) {
  if (v == null || !isFinite(v)) return "--";
  if (siOk(units)) {
    let m = v === 0 ? 0 : Math.floor(Math.log(Math.abs(v)) / Math.log(1000));
    m = Math.max(-8, Math.min(8, m));
    const s = Number((v / Math.pow(1000, m)).toPrecision(3));
    return `${s} ${PREFIX[m + 8]}${units}`;
  }
  return `${Number(v.toPrecision(4))} ${units || ""}`.trim();
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function select(options, onChange) {
  const s = el("select");
  for (const [v, label] of options) {
    const o = el("option", null, label);
    o.value = v;
    s.append(o);
  }
  s.onchange = () => onChange(s.value);
  return s;
}

class SinkView {
  constructor(info, parent) {
    this.id = info.id;
    this.S = null;                 // state from 'hello' + updates
    this.inline = false;           // "Values on plot" (this browser only)
    this.ws = null;
    this.u = null;
    this.drag = null;              // line being dragged: {kind, n, orient, value}
    this.rows = new Map();         // "m1" / "t2" -> row elements
    this.buildDom(parent);
    this.connect();
  }

  // ---------------------------------------------------------------- DOM
  buildDom(parent) {
    const card = this.card = el("section", "sink");
    card.id = "sink-" + this.id;
    const col = el("div", "plotcol");
    this.titleEl = el("div", "title");
    this.plotEl = el("div", "plot");
    this.deltaInline = el("div", "delta-inline");
    this.deltaInline.hidden = true;
    col.append(this.titleEl, this.plotEl, this.deltaInline);

    const fold = this.fold = el("button", "fold", "▶");
    fold.title = "Collapse / expand the side panel";
    fold.onclick = () => {
      card.classList.toggle("collapsed");
      fold.textContent = card.classList.contains("collapsed") ? "◀" : "▶";
    };

    const panel = this.panel = el("aside", "panel");

    // run control
    this.runBox = el("fieldset");
    this.runBox.append(el("legend", null, "Run control"));
    this.statusEl = el("div", "status");
    const buttons = el("div", "buttons");
    for (const [cmd, label, tip] of [["run", "Run", "Continuous update"],
                                     ["single", "Single", "Capture one frame (next trigger), then stop"],
                                     ["stop", "Stop", "Freeze the display"]]) {
      const b = el("button", null, label);
      b.title = tip;
      b.onclick = () => this.send({ cmd });
      buttons.append(b);
    }
    this.runBox.append(this.statusEl, buttons);

    // markers: rows (updated in place), add buttons, values-on-plot
    const mk = this.mkBox = el("fieldset");
    mk.append(el("legend", null, "Markers"));
    this.rowsEl = el("div");
    this.noneEl = el("div", "none", "none");
    this.addBar = el("div", "addbar");
    for (const [label, tip, fn] of [
      ["+ H", "Add a horizontal marker (a Y value)", () => this.addMarker("h")],
      ["+ V", "Add a vertical marker (an X value)", () => this.addMarker("v")],
      ["+ T", "Add a trace cursor", () => this.addCursor("x")],
      ["+ Pk", "Add a peak cursor", () => this.addCursor("peak")],
      ["Clear", "Remove all markers and cursors", () => {
        this.send({ cmd: "clear_markers" });
        this.send({ cmd: "clear_trace_markers" });
      }]]) {
      const b = el("button", null, label);
      b.title = tip;
      b.onclick = fn;
      this.addBar.append(b);
    }
    const tog = el("label", "inline-toggle");
    const cb = el("input");
    cb.type = "checkbox";
    cb.onchange = () => { this.inline = cb.checked; this.redraw(); };
    tog.append(cb, document.createTextNode("Values on plot"));
    mk.append(this.rowsEl, this.noneEl, this.addBar, tog);

    // T2 - T1
    this.deltaBox = el("fieldset");
    this.deltaBox.append(el("legend", null, "T2 − T1"));
    this.deltaEl = el("div", "delta");
    this.deltaBox.append(this.deltaEl);
    this.deltaBox.hidden = true;

    // processing and trigger settings
    const pr = this.procBox = el("fieldset", "settings");
    pr.append(el("legend", null, "Processing"));
    this.traceSel = select(TRACE_MODES, (v) => this.send({ cmd: "trace_mode", value: v }));
    this.avgIn = el("input");
    this.avgIn.type = "number";
    this.avgIn.min = 1;
    this.avgIn.title = "Number of frames to average";
    this.avgIn.onchange = () => {
      const v = Math.round(Number(this.avgIn.value));
      if (v >= 1) this.send({ cmd: "avg_count", value: v });
    };
    this.avgRow = el("label", "setting", "Averages");
    this.avgRow.append(this.avgIn);
    const reset = el("button", null, "Reset trace");
    reset.onclick = () => this.send({ cmd: "reset_trace" });
    this.trigSel = select(TRIGGER_MODES, (v) => this.send({ cmd: "trigger_mode", value: v }));
    const tr = el("label", "setting", "Trace");
    tr.append(this.traceSel);
    const tg = el("label", "setting", "Trigger");
    tg.append(this.trigSel);
    pr.append(tr, this.avgRow, tg, reset);

    panel.append(this.runBox, mk, this.deltaBox, pr);
    card.append(col, fold, panel);
    parent.append(card);

    this.dialog = this.buildLabelDialog();
    card.append(this.dialog);
  }

  // small dialog for editing an axis label ("Label [units]")
  buildLabelDialog() {
    const d = el("dialog", "label-dialog");
    const form = el("form");
    form.method = "dialog";
    this.dlgTitle = el("div", "dlg-title");
    this.dlgInput = el("input");
    this.dlgInput.type = "text";
    this.dlgInput.maxLength = 100;
    const hint = el("div", "dlg-hint", "Use “Label [units]” to set units, e.g. Voltage [mV]");
    const row = el("div", "dlg-buttons");
    const ok = el("button", null, "OK");
    ok.value = "ok";
    const cancel = el("button", null, "Cancel");
    cancel.value = "cancel";
    row.append(cancel, ok);
    form.append(this.dlgTitle, this.dlgInput, hint, row);
    d.append(form);
    d.addEventListener("close", () => {
      if (d.returnValue !== "ok" || !this.dlgAxis) return;
      const raw = this.dlgInput.value.trim();
      const m = raw.match(/^(.*?)\s*\[(.*)\]\s*$/);
      const text = m ? m[1] : raw, units = m ? m[2] : "";
      this.send({ cmd: this.dlgAxis === "x" ? "set_xlabel" : "set_ylabel", text, units });
    });
    return d;
  }

  editLabel(axis) {
    if (!this.S || !this.S.editable) return;
    const { text, units } = this.S.labels[axis];
    this.dlgAxis = axis;
    this.dlgTitle.textContent = `${axis.toUpperCase()} axis label`;
    this.dlgInput.value = units ? `${text} [${units}]` : text;
    this.dialog.returnValue = "";
    this.dialog.showModal();
    this.dlgInput.select();
  }

  // ---------------------------------------------------------------- socket
  connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = this.ws = new WebSocket(`${proto}://${location.host}/ws/${encodeURIComponent(this.id)}`);
    ws.binaryType = "arraybuffer";
    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") this.onJson(JSON.parse(ev.data));
      else this.onFrame(ev.data);
    };
    ws.onopen = () => this.card.classList.remove("offline");
    ws.onclose = () => {
      this.card.classList.add("offline");
      this.statusEl.textContent = "DISCONNECTED";
      setTimeout(() => this.connect(), 2000);
    };
  }

  send(msg) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  // ---------------------------------------------------------------- state
  theme() {
    const t = this.S ? this.S.theme : "auto";
    if (t === "light" || t === "dark") return t;
    return darkQuery.matches ? "dark" : "light";
  }

  onJson(m) {
    if (m.type === "hello") return this.onHello(m);
    const S = this.S;
    if (!S) return;
    switch (m.type) {
      case "marker":
        if (m.marker) S.markers.set(m.n, m.marker); else S.markers.delete(m.n);
        break;
      case "tmarker":
        if (m.tmarker) S.tmarkers.set(m.n, m.tmarker); else S.tmarkers.delete(m.n);
        S.delta = m.delta;
        break;
      case "readouts":
        S.tmarkers = new Map(m.tmarkers.map((t) => [t.n, t]));
        S.delta = m.delta;
        break;
      case "labels":
        S.labels = m.labels;
        S.markers = new Map(m.markers.map((x) => [x.n, x]));
        S.tmarkers = new Map(m.tmarkers.map((t) => [t.n, t]));
        S.delta = m.delta;
        break;
      case "xaxis":
        S.x_axis = m.x_axis; S.x_range = m.x_range;
        if (this.u) this.u.setScale("x", { min: S.x_range[0], max: S.x_range[1] });
        break;
      case "yrange":
        S.y_axis = m.y_axis;
        this.makePlot();
        break;
      case "status":
        S.status = m.status;
        break;
      case "setting":
        S.settings[m.key] = m.value;
        break;
    }
    this.keepDrag();
    this.renderPanel();
    this.redraw();
  }

  onHello(m) {
    this.S = Object.assign({}, m, {
      markers: new Map(m.markers.map((x) => [x.n, x])),
      tmarkers: new Map(m.tmarkers.map((t) => [t.n, t])),
      settings: m.settings || {},
    });
    this.drag = null;
    this.titleEl.textContent = m.name || "";
    this.titleEl.hidden = !m.name;
    this.runBox.hidden = !m.controls;
    this.card.classList.toggle("readonly", !m.editable);
    this.applyTheme();
    this.makePlot();
    this.renderPanel();
  }

  // While a line is dragged, the server echoes slightly older positions;
  // keep the local position until the drag ends.
  keepDrag() {
    const d = this.drag;
    if (!d) return;
    if (d.kind === "m") {
      const m = this.S.markers.get(d.n);
      if (m) { m.value = d.value; m.value_text = fmtValue(d.value, this.S.labels[d.orient === "h" ? "y" : "x"].units); }
    } else {
      const c = this.S.tmarkers.get(d.n);
      if (c) c.x = d.value;
    }
  }

  applyTheme() {
    const dark = this.theme() === "dark";
    if (this === views[0]) document.body.classList.toggle("dark", dark);
    const th = this.S.themes[this.theme()];
    this.card.style.background = th.bg;
    this.card.style.color = th.fg;
  }

  // ---------------------------------------------------------------- plot
  makePlot() {
    const S = this.S;
    if (this.u) { this.u.destroy(); this.u = null; }
    const th = S.themes[this.theme()];
    const dark = this.theme() === "dark";
    const grid = dark ? "rgba(255,255,255,0.14)" : "rgba(0,0,0,0.12)";
    const self = this;
    const axis = (key) => ({
      stroke: th.fg,
      font: "12px system-ui, sans-serif",
      labelFont: "bold 12px system-ui, sans-serif",
      grid: { stroke: grid, width: 1 },
      ticks: { stroke: th.axis, width: 1 },
      label: "",
      values: (u, splits, _i, _space, incr) => {
        const sc = self.scale(key);
        // enough decimals to show the tick spacing exactly (0.25 -> 2)
        const step = Math.abs((incr || 1) / sc.f);
        let dec = 0;
        while (dec < 6 && Math.abs(step * 10 ** dec - Math.round(step * 10 ** dec)) > 1e-6 * 10 ** dec) dec++;
        return splits.map((v) => {
          const t = (v / sc.f).toFixed(dec);
          return /^-0(\.0*)?$/.test(t) ? t.slice(1) : t;
        });
      },
    });
    const ya = S.y_axis;
    const opts = {
      width: Math.max(100, this.plotEl.clientWidth),
      height: Math.max(100, this.plotEl.clientHeight),
      legend: { show: false },
      cursor: {
        drag: { x: true, y: false },
        bind: { dblclick: () => () => { self.resetZoom(); return null; } },
      },
      scales: {
        x: { time: false, auto: false },
        y: ya.autoscale ? { auto: true } : { auto: false, range: () => [ya.min, ya.max] },
      },
      series: [{}].concat(S.curves.map((c) => ({
        label: c.name, stroke: c.color[this.theme()], width: 1, points: { show: false },
      }))),
      axes: [axis("x"), axis("y")],
      hooks: {
        setScale: [(u, key) => self.updateAxisLabel(u, key)],
        draw: [(u) => self.drawOverlays(u)],
      },
    };
    const empty = [new Float64Array(0)].concat(S.curves.map(() => new Float32Array(0)));
    this.u = new uPlot(opts, this.data || empty, this.plotEl);
    this.attachEditing();
    this.resetZoom();
    if (!this.ro) {
      this.ro = new ResizeObserver(() => this.resize());
      this.ro.observe(this.plotEl);
    }
    this.resize();
  }

  scale(key) {
    const sc = this.u && this.u.scales[key];
    const lbl = this.S.labels[key];
    if (!sc || sc.min == null) return { f: 1, p: "" };
    return axisScale(lbl.units, sc.min, sc.max);
  }

  updateAxisLabel(u, key) {
    const i = key === "x" ? 0 : 1;
    u.axes[i].label = axisLabel(this.S.labels[key], this.scale(key));
  }

  resetZoom() {
    if (!this.u || !this.S) return;
    this.u.setScale("x", { min: this.S.x_range[0], max: this.S.x_range[1] });
  }

  resize() {
    if (!this.u) return;
    const w = Math.max(100, this.plotEl.clientWidth), h = Math.max(100, this.plotEl.clientHeight);
    this.u.setSize({ width: w, height: h });
    const plotW = Math.round(this.u.bbox.width / devicePixelRatio) || w;
    if (plotW !== this.sentWidth) {
      this.sentWidth = plotW;
      this.send({ cmd: "view", width: plotW });
    }
  }

  onFrame(buf) {
    const dv = new DataView(buf);
    const magic = String.fromCharCode(dv.getUint8(0), dv.getUint8(1), dv.getUint8(2), dv.getUint8(3));
    if (magic !== "GSF1") return;
    const flags = dv.getUint16(8, true), nc = dv.getUint16(10, true), n = dv.getUint32(12, true);
    const x0 = dv.getFloat64(16, true), dx = dv.getFloat64(24, true);
    const x = new Float64Array(n);
    const pairs = flags & 1;
    for (let i = 0; i < n; i++) x[i] = x0 + (pairs ? (i >> 1) : i) * dx;
    const ys = [];
    for (let k = 0; k < nc; k++) ys.push(new Float32Array(buf, 32 + k * n * 4, n));
    this.data = [x].concat(ys);
    if (this.u) {
      // reset=true recomputes the visible index window; X keeps its range
      // (auto: false) and a fixed Y keeps its range function
      this.u.setData(this.data, true);
      if (this.S.y_axis.autoscale) {
        let lo = Infinity, hi = -Infinity;
        for (const y of ys) for (let i = 0; i < y.length; i++) {
          const v = y[i];
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
        if (isFinite(lo) && isFinite(hi)) {
          const pad = (hi - lo) * 0.05 || 1;
          this.u.setScale("y", { min: lo - pad, max: hi + pad });
        }
      }
    }
  }

  redraw() { if (this.u) this.u.redraw(false); }

  // ---------------------------------------------------------------- editing
  attachEditing() {
    const u = this.u, over = u.over;
    // capture phase + preventDefault: a grabbed line is dragged instead of
    // starting uPlot's drag-zoom (also blocks the mouse events that follow)
    over.addEventListener("pointerdown", (e) => this.onPointerDown(e), true);
    over.addEventListener("pointermove", (e) => this.onPointerMove(e));
    over.addEventListener("pointerup", (e) => this.onPointerUp(e));
    over.addEventListener("pointercancel", (e) => this.onPointerUp(e));
    // double-click an axis (outside the plot area) to rename it
    u.root.addEventListener("dblclick", (e) => {
      const r = over.getBoundingClientRect();
      if (e.clientY > r.bottom) this.editLabel("x");
      else if (e.clientX < r.left) this.editLabel("y");
    });
  }

  local(e) {
    const r = this.u.over.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  }

  hitTest(px, py) {
    const S = this.S, u = this.u;
    let best = null, bestD = HIT_PX;
    for (const m of S.markers.values()) {
      if (!m.visible) continue;
      const d = m.orient === "h" ? Math.abs(py - u.valToPos(m.value, "y"))
                                 : Math.abs(px - u.valToPos(m.value, "x"));
      if (d < bestD) { bestD = d; best = { kind: "m", n: m.n, orient: m.orient }; }
    }
    for (const c of S.tmarkers.values()) {
      if (!c.visible || c.mode !== "x") continue;
      const d = Math.abs(px - u.valToPos(c.x, "x"));
      if (d < bestD) { bestD = d; best = { kind: "t", n: c.n, orient: "v" }; }
    }
    return best;
  }

  onPointerDown(e) {
    if (!this.S || !this.S.editable || e.button > 0) return;
    const [px, py] = this.local(e);
    const hit = this.hitTest(px, py);
    if (!hit) return;
    e.preventDefault();
    e.stopPropagation();
    this.u.over.setPointerCapture(e.pointerId);
    this.drag = Object.assign(hit, { pointer: e.pointerId, value: null, pending: false });
    this.onPointerMove(e);
  }

  onPointerMove(e) {
    const [px, py] = this.local(e);
    const d = this.drag;
    if (!d) {                                   // hover: show what can be grabbed
      const hit = this.S && this.S.editable && this.u ? this.hitTest(px, py) : null;
      this.u.over.style.cursor = hit ? (hit.orient === "h" ? "ns-resize" : "ew-resize") : "";
      return;
    }
    if (e.pointerId !== d.pointer) return;
    d.value = d.orient === "h" ? this.u.posToVal(py, "y") : this.u.posToVal(px, "x");
    this.keepDrag();
    this.redraw();
    this.renderPanel();
    if (!d.pending) {                           // at most one move per animation frame
      d.pending = true;
      requestAnimationFrame(() => {
        d.pending = false;
        if (this.drag === d) this.sendMove(d, false);
      });
    }
  }

  onPointerUp(e) {
    const d = this.drag;
    if (!d || e.pointerId !== d.pointer) return;
    this.drag = null;
    if (d.value != null) this.sendMove(d, true);
    try { this.u.over.releasePointerCapture(e.pointerId); } catch (_) { /* already released */ }
  }

  sendMove(d, final) {
    if (d.kind === "m") this.send({ cmd: "move_marker", n: d.n, value: d.value, final });
    else this.send({ cmd: "move_trace_marker", n: d.n, x: d.value, snap: final });
  }

  center(axis) {
    const sc = this.u && this.u.scales[axis];
    if (!sc || sc.min == null) return 0;
    return (sc.min + sc.max) / 2;
  }

  addMarker(orient) {
    this.send({ cmd: "add_marker", orient, value: this.center(orient === "h" ? "y" : "x"), text: "" });
  }

  addCursor(mode) {
    this.send({ cmd: "add_trace_marker", mode, x: this.center("x"), trace: 0 });
  }

  // markers, cursors and legend, drawn on the plot canvas
  drawOverlays(u) {
    const S = this.S, t = this.theme(), th = S.themes[t];
    const ctx = u.ctx, r = devicePixelRatio;
    const { left, top, width, height } = u.bbox;
    ctx.save();
    ctx.beginPath();
    ctx.rect(left, top, width, height);
    ctx.clip();
    ctx.font = `${13 * r}px system-ui, sans-serif`;
    ctx.textAlign = "left";          // uPlot leaves "right" from its axis numbers
    ctx.textBaseline = "bottom";

    const label = (text, x, y, color, anchor) => {
      const w = ctx.measureText(text).width, h = 16 * r, pad = 3 * r;
      let bx = x, by = y - h;
      if (anchor === "middle") by = y - h / 2;
      if (bx + w + 2 * pad > left + width) bx = left + width - w - 2 * pad;
      if (bx < left) bx = left;
      ctx.fillStyle = th.label_fill;
      ctx.fillRect(bx, by, w + 2 * pad, h);
      ctx.fillStyle = color;
      ctx.fillText(text, bx + pad, by + h - 2 * r);
    };
    const dragged = (kind, n) => this.drag && this.drag.kind === kind && this.drag.n === n;

    for (const m of S.markers.values()) {
      if (!m.visible) continue;
      const color = m.color[t];
      const text = this.inline || dragged("m", m.n) ? `${m.tag}: ${m.value_text}` : m.tag;
      ctx.strokeStyle = color;
      ctx.lineWidth = (dragged("m", m.n) ? 3 : 2) * r;
      ctx.setLineDash([2 * r, 3 * r]);
      ctx.beginPath();
      if (m.orient === "h") {
        const y = u.valToPos(m.value, "y", true);
        ctx.moveTo(left, y); ctx.lineTo(left + width, y); ctx.stroke();
        label(text, left + 0.55 * width, y - 2 * r, color);
      } else {
        const x = u.valToPos(m.value, "x", true);
        ctx.moveTo(x, top); ctx.lineTo(x, top + height); ctx.stroke();
        label(text, x + 3 * r, top + 0.1 * height, color, "middle");
      }
    }

    for (const c of S.tmarkers.values()) {
      if (!c.visible) continue;
      const color = c.color[t];
      const [xv, yv] = c.xy;
      const lineX = dragged("t", c.n) ? c.x : (xv != null ? xv : c.x);
      const x = u.valToPos(lineX, "x", true);
      ctx.strokeStyle = color;
      ctx.lineWidth = (dragged("t", c.n) ? 2 : 1) * r;
      ctx.setLineDash([4 * r, 3 * r]);
      ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + height); ctx.stroke();
      ctx.setLineDash([]);
      if (yv != null && !dragged("t", c.n)) {
        const y = u.valToPos(yv, "y", true), d = 5.5 * r;
        ctx.beginPath();
        ctx.moveTo(x, y - d); ctx.lineTo(x + d, y); ctx.lineTo(x, y + d); ctx.lineTo(x - d, y);
        ctx.closePath();
        ctx.fillStyle = color; ctx.fill();
        ctx.strokeStyle = th.dot_edge; ctx.lineWidth = 1 * r; ctx.stroke();
      }
      const text = this.inline ? `${c.tag}: ${c.x_text}, ${c.y_text}` : c.tag;
      const pos = 0.04 + 0.13 * ((c.n - 1) % 4);
      label(text, x + 3 * r, top + height * (1 - pos), color);
    }

    // legend (top right), like the Qt sink
    if (S.curves.length > 1) {
      const rowH = 18 * r, pad = 6 * r, sw = 22 * r;
      const w = Math.max(...S.curves.map((c) => ctx.measureText(c.name).width)) + sw + 3 * pad;
      const x = left + width - w - 10 * r, y = top + 10 * r;
      ctx.fillStyle = th.label_fill;
      ctx.fillRect(x, y, w, rowH * S.curves.length + pad);
      S.curves.forEach((c, k) => {
        const yy = y + pad / 2 + rowH * (k + 0.5);
        ctx.strokeStyle = c.color[t]; ctx.lineWidth = 1.5 * r; ctx.setLineDash([]);
        ctx.beginPath(); ctx.moveTo(x + pad, yy); ctx.lineTo(x + pad + sw, yy); ctx.stroke();
        ctx.fillStyle = th.fg; ctx.textBaseline = "middle";
        ctx.fillText(c.name, x + 2 * pad + sw, yy);
      });
    }
    ctx.restore();
  }

  // ---------------------------------------------------------------- panel
  // Rows are kept and updated in place (not rebuilt), so clicks on their
  // checkboxes and buttons are never lost to the 10/s readout updates.
  renderPanel() {
    const S = this.S, t = this.theme(), th = S.themes[t];
    const st = S.status || "";
    this.statusEl.textContent = st;
    this.statusEl.style.color = st.startsWith("STOP") ? th.status.stop
      : (st.startsWith("RUN") || st.startsWith("TRIG")) ? th.status.ok : th.status.wait;

    const want = [
      ...[...S.markers.values()].sort((a, b) => a.n - b.n).map((m) => ({
        key: "m" + m.n, kind: "m", n: m.n, title: m.title, color: m.color[t], visible: m.visible,
        value: this.drag && this.drag.kind === "m" && this.drag.n === m.n
          ? `${m.orient === "h" ? "Y" : "X"} = ${m.value_text}` : m.readout,
        removable: m.n !== 0 })),
      ...[...S.tmarkers.values()].sort((a, b) => a.n - b.n).map((c) => ({
        key: "t" + c.n, kind: "t", n: c.n, title: c.tag, color: c.color[t], visible: c.visible,
        value: c.readout, removable: true }))];
    const keys = new Set(want.map((r) => r.key));
    for (const [k, row] of this.rows) if (!keys.has(k)) { row.el.remove(); this.rows.delete(k); }
    let prev = null;
    for (const r of want) {
      let row = this.rows.get(r.key);
      if (!row) row = this.makeRow(r);
      if (row.titleEl.textContent !== r.title) row.titleEl.textContent = r.title;
      if (row.valueEl.textContent !== r.value) row.valueEl.textContent = r.value;
      if (row.color !== r.color) {
        row.color = r.color;
        row.label.style.color = r.color;
        row.cb.style.accentColor = r.color;
      }
      if (row.cb.checked !== r.visible) row.cb.checked = r.visible;
      row.cb.disabled = !S.editable;
      row.del.hidden = !r.removable || !S.editable;
      // keep sorted order without touching rows that are already in place
      const next = prev ? prev.nextSibling : this.rowsEl.firstChild;
      if (next !== row.el) this.rowsEl.insertBefore(row.el, next);
      prev = row.el;
    }
    this.noneEl.hidden = want.length > 0;
    this.addBar.hidden = !S.editable;

    const d = S.delta;
    this.deltaBox.hidden = !d;
    if (d) {
      const txt = `ΔX = ${d.dx_text}\nΔY = ${d.dy_text}`;
      if (this.deltaEl.textContent !== txt) this.deltaEl.textContent = txt;
    }

    // processing / trigger settings (don't fight a control being used)
    const se = S.settings || {};
    this.procBox.hidden = !S.editable || !("trace_mode" in se);
    const setSel = (sel, v) => {
      if (v != null && document.activeElement !== sel && sel.value !== String(v)) sel.value = v;
    };
    setSel(this.traceSel, se.trace_mode);
    setSel(this.trigSel, se.trigger_mode);
    this.avgRow.hidden = se.trace_mode !== "average";
    if (document.activeElement !== this.avgIn && se.avg_count != null) this.avgIn.value = se.avg_count;
  }

  makeRow(r) {
    const rowEl = el("div", "row");
    const head = el("div", "row-head");
    const label = el("label");
    const cb = el("input");
    cb.type = "checkbox";
    cb.onchange = () => this.send(r.kind === "m"
      ? { cmd: "set_marker_visible", n: r.n, on: cb.checked }
      : { cmd: "set_trace_marker_visible", n: r.n, on: cb.checked });
    const titleEl = el("span");
    label.append(cb, titleEl);
    const del = el("button", "del", "×");
    del.title = "Remove";
    del.onclick = () => this.send(r.kind === "m"
      ? { cmd: "remove_marker", n: r.n } : { cmd: "remove_trace_marker", n: r.n });
    head.append(label, del);
    const valueEl = el("div", "value");
    rowEl.append(head, valueEl);
    const row = { el: rowEl, label, cb, titleEl, valueEl, del, color: null };
    this.rows.set(r.key, row);
    return row;
  }
}

// ------------------------------------------------------------------ page
const views = [];

async function main() {
  const sinks = await (await fetch("/api/sinks")).json();
  const want = decodeURIComponent(location.hash.slice(1));
  const shown = want ? sinks.filter((s) => s.id === want) : sinks;
  const where = document.getElementById("where");
  if (want) {
    document.body.classList.add("single");
    where.innerHTML = "";
    const a = el("a", null, "all sinks");
    a.href = "/";
    a.onclick = () => { location.hash = ""; location.reload(); };
    where.append(document.createTextNode((shown[0] ? shown[0].name : want) + " · "), a);
  } else {
    where.textContent = `${sinks.length} sink${sinks.length === 1 ? "" : "s"}`;
  }
  document.getElementById("empty").hidden = shown.length > 0;
  const parent = document.getElementById("sinks");
  for (const s of shown) views.push(new SinkView(s, parent));
  darkQuery.addEventListener("change", () => views.forEach((v) => {
    if (v.S && v.S.theme === "auto") { v.applyTheme(); v.makePlot(); v.renderPanel(); }
  }));
  window.addEventListener("hashchange", () => location.reload());
}

main();

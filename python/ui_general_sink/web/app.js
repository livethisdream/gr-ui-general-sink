// Copyright 2026 Neil Rogers. SPDX-License-Identifier: GPL-3.0-or-later
// General Sink web front end: one card per sink, each with its own WebSocket.
// All display state comes from the server's ViewModel (see web_protocol.py);
// this page only draws it and sends commands back.
"use strict";

const PREFIX = ["y", "z", "a", "f", "p", "n", "µ", "m", "", "k", "M", "G", "T", "P", "E", "Z", "Y"];
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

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

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

class SinkView {
  constructor(info, parent) {
    this.id = info.id;
    this.S = null;                 // state from 'hello' + updates
    this.inline = false;           // "Values on plot" (this browser only)
    this.ws = null;
    this.u = null;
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
    this.runBox = el("fieldset");
    this.runBox.append(el("legend", null, "Run control"));
    this.statusEl = el("div", "status");
    this.buttons = el("div", "buttons");
    for (const [cmd, label, tip] of [["run", "Run", "Continuous update"],
                                     ["single", "Single", "Capture one frame (next trigger), then stop"],
                                     ["stop", "Stop", "Freeze the display"]]) {
      const b = el("button", null, label);
      b.title = tip;
      b.onclick = () => this.send({ cmd });
      this.buttons.append(b);
    }
    this.runBox.append(this.statusEl, this.buttons);

    const mk = el("fieldset");
    mk.append(el("legend", null, "Markers"));
    this.rowsEl = el("div");
    this.noneEl = el("div", "none", "none");
    const tog = el("label", "inline-toggle");
    const cb = el("input");
    cb.type = "checkbox";
    cb.onchange = () => { this.inline = cb.checked; this.redraw(); };
    tog.append(cb, document.createTextNode("Values on plot"));
    mk.append(this.rowsEl, this.noneEl, tog);

    this.deltaBox = el("fieldset");
    this.deltaBox.append(el("legend", null, "T2 − T1"));
    this.deltaEl = el("div", "delta");
    this.deltaBox.append(this.deltaEl);
    this.deltaBox.hidden = true;

    panel.append(this.runBox, mk, this.deltaBox);
    card.append(col, fold, panel);
    parent.append(card);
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
    }
    this.renderPanel();
    this.redraw();
  }

  onHello(m) {
    this.S = Object.assign({}, m, {
      markers: new Map(m.markers.map((x) => [x.n, x])),
      tmarkers: new Map(m.tmarkers.map((t) => [t.n, t])),
    });
    this.titleEl.textContent = m.name || "";
    this.titleEl.hidden = !m.name;
    this.runBox.hidden = !m.controls;
    this.applyTheme();
    this.makePlot();
    this.renderPanel();
  }

  applyTheme() {
    const dark = this.theme() === "dark";
    this.card.classList.toggle("dark-card", dark);
    // the page follows the first sink's theme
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

    for (const m of S.markers.values()) {
      if (!m.visible) continue;
      const color = m.color[t];
      const text = this.inline ? `${m.tag}: ${m.value_text}` : m.tag;
      ctx.strokeStyle = color;
      ctx.lineWidth = 2 * r;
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
      const x = u.valToPos(xv != null ? xv : c.x, "x", true);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1 * r;
      ctx.setLineDash([4 * r, 3 * r]);
      ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, top + height); ctx.stroke();
      ctx.setLineDash([]);
      if (yv != null) {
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
  renderPanel() {
    const S = this.S, t = this.theme(), th = S.themes[t];
    const st = S.status || "";
    this.statusEl.textContent = st;
    this.statusEl.style.color = st.startsWith("STOP") ? th.status.stop
      : (st.startsWith("RUN") || st.startsWith("TRIG")) ? th.status.ok : th.status.wait;

    this.rowsEl.textContent = "";
    const rows = [...[...S.markers.values()].sort((a, b) => a.n - b.n).map((m) => ({
      title: m.title, value: m.readout, color: m.color[t], visible: m.visible })),
                  ...[...S.tmarkers.values()].sort((a, b) => a.n - b.n).map((c) => ({
      title: c.tag, value: c.readout, color: c.color[t], visible: c.visible }))];
    for (const r of rows) {
      const row = el("div", "row");
      const lab = el("label");
      lab.style.color = r.color;
      const sw = el("span", "swatch" + (r.visible ? "" : " off"));
      sw.style.borderColor = r.color;
      sw.style.background = r.color;
      lab.append(sw, document.createTextNode(r.title));
      row.append(lab, el("div", "value", r.value));
      this.rowsEl.append(row);
    }
    this.noneEl.hidden = rows.length > 0;

    const d = S.delta;
    this.deltaBox.hidden = !d;
    if (d) this.deltaEl.textContent = `ΔX = ${d.dx_text}\nΔY = ${d.dy_text}`;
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

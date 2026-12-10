#!/usr/bin/env python3
"""
QT GUI General Sink

A streaming (scrolling) sink, similar to QT GUI Time Sink, with a general X
axis (point n at x = x_start + n*x_step) and editable X/Y labels and units:
  * set in GRC properties (and live via callbacks, e.g. from a QT GUI Entry)
  * edited at runtime: double-click an axis, or right-click > "Edit X/Y label..."
    Type "Voltage [mV]" to set both the label and units.

Markers: dotted horizontal (constant Y) or vertical (constant X) reference lines
with a value readout and optional text. Set them in GRC, by callback
(set_marker), or at runtime (right-click > Add marker; drag to move).

Trace markers: scope-style cursors that sit on a trace and read out (x, y),
either at a chosen X (draggable) or tracking the trace's peak. With two on,
the delta (dX, dY) is shown under the plot.

Requires: pyqtgraph  (sudo apt install python3-pyqtgraph)
"""

import re
import threading

import numpy as np
import pyqtgraph as pg
from gnuradio import gr
from PyQt5 import QtCore, QtWidgets

_UNITS_RE = re.compile(r"^(.*?)\s*\[(.*)\]\s*$")


class _EditableAxis(pg.AxisItem):
    """Axis that calls back on double-click so the label can be edited."""

    def __init__(self, orientation, on_edit, **kw):
        super().__init__(orientation, **kw)
        self._on_edit = on_edit

    def mouseClickEvent(self, ev):
        if ev.double() and ev.button() == QtCore.Qt.LeftButton:
            ev.accept()
            self._on_edit(self.orientation)
        else:
            super().mouseClickEvent(ev)


class _Bridge(QtCore.QObject):
    """Marshals setter calls from any thread onto the Qt GUI thread."""
    label = QtCore.pyqtSignal(str, str, str)       # axis, text, units
    yrange = QtCore.pyqtSignal(float, float)
    period = QtCore.pyqtSignal(float)
    xrange = QtCore.pyqtSignal(float, float)
    marker = QtCore.pyqtSignal(int, str, float, str)  # n, orient, value, text
    clear = QtCore.pyqtSignal()
    tmarker = QtCore.pyqtSignal(int, str, float, int)  # n, mode, x, trace
    tclear = QtCore.pyqtSignal()


_TRACE_COLORS = [(255, 255, 255), (255, 150, 40), (120, 200, 255), (200, 255, 80)]
_TMODE = {"x": "x", "at x": "x", "peak": "peak", "max": "peak"}


_MARKER_COLORS = [(255, 200, 0), (255, 80, 255), (80, 255, 120), (255, 255, 255)]
_ORIENT = {"h": "h", "horizontal": "h", "v": "v", "vertical": "v"}


class general_sink(gr.sync_block):
    def __init__(self, itype="float", size=1024, x_start=0.0, x_step=1.0,
                 name="",
                 xlabel="Time", xunits="s", ylabel="Amplitude", yunits="",
                 ymin=-1.0, ymax=1.0, autoscale=False, update_time=0.10,
                 grid=True, nconnections=1, samp_rate=None, markers=(),
                 trace_markers=()):
        # samp_rate is a convenience for time plots: x_step = 1/samp_rate
        if samp_rate:
            x_step = 1.0 / float(samp_rate)
        self._complex = (itype == "complex")
        dtype = np.complex64 if self._complex else np.float32
        nconnections = max(1, int(nconnections))
        gr.sync_block.__init__(self, name="General Sink",
                               in_sig=[dtype] * nconnections, out_sig=None)

        # ---- shared state (scheduler thread writes, GUI thread reads) ----
        self._lock = threading.Lock()
        self._size = int(size)
        self._buf = np.zeros((nconnections, self._size), dtype=dtype)
        self._x_start, self._x_step = float(x_start), float(x_step)
        self._t = self._make_x()
        self._fresh = False
        self._labels = {"x": [xlabel, xunits], "y": [ylabel, yunits]}

        # ---- widget (built in GUI thread: top_block __init__) ----
        self.widget = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(self.widget)
        lay.setContentsMargins(0, 0, 0, 0)

        axes = {o: _EditableAxis(o, self._edit_label) for o in ("bottom", "left")}
        self._plot = pg.PlotWidget(axisItems=axes, title=name or None)
        self._plot.showGrid(x=grid, y=grid, alpha=0.3)
        lay.addWidget(self._plot)
        self._delta = QtWidgets.QLabel()
        self._delta.setStyleSheet("font-family: monospace; padding: 2px 6px;")
        self._delta.setVisible(False)
        lay.addWidget(self._delta)

        ncurves = nconnections * (2 if self._complex else 1)
        if ncurves > 1:
            self._plot.addLegend()
        self._curves = []
        for i in range(nconnections):
            parts = ("Re", "Im") if self._complex else ("",)
            for j, p in enumerate(parts):
                k = len(self._curves)
                lbl = f"Data {i}" + (f" {p}" if p else "")
                self._curves.append(self._plot.plot(
                    pen=pg.mkPen(pg.intColor(k, hues=max(ncurves, 2)), width=1),
                    name=lbl))

        vb = self._plot.getViewBox()
        vb.menu.addSeparator()
        vb.menu.addAction("Edit X label...").triggered.connect(
            lambda: self._edit_label("bottom"))
        vb.menu.addAction("Edit Y label...").triggered.connect(
            lambda: self._edit_label("left"))
        vb.menu.addSeparator()
        vb.menu.addAction("Add horizontal marker").triggered.connect(
            lambda: self._add_marker_here("h"))
        vb.menu.addAction("Add vertical marker").triggered.connect(
            lambda: self._add_marker_here("v"))
        vb.menu.addAction("Clear markers").triggered.connect(self._apply_clear)
        vb.menu.addSeparator()
        vb.menu.addAction("Add trace marker").triggered.connect(
            lambda: self._add_tmarker_here("x"))
        vb.menu.addAction("Add peak marker").triggered.connect(
            lambda: self._add_tmarker_here("peak"))
        vb.menu.addAction("Clear trace markers").triggered.connect(self._apply_tclear)
        self._tmarkers = {}  # n -> {"line", "dot", "mode", "trace", "xy"}
        self._last = [None] * len(self._curves)   # last plotted y per curve
        self._markers = {}   # n -> {"line": InfiniteLine, "orient": "h"/"v", "text": str}

        self._bridge = _Bridge()
        self._bridge.label.connect(self._apply_label)
        self._bridge.yrange.connect(self._apply_yrange)
        self._bridge.period.connect(self._apply_period)
        self._bridge.xrange.connect(self._apply_xrange)
        self._bridge.marker.connect(self._apply_marker)
        self._bridge.clear.connect(self._apply_clear)
        self._bridge.tmarker.connect(self._apply_tmarker)
        self._bridge.tclear.connect(self._apply_tclear)

        self._apply_label("x", xlabel, xunits)
        self._apply_label("y", ylabel, yunits)
        if autoscale:
            self._plot.enableAutoRange(axis="y")
        else:
            self._apply_yrange(ymin, ymax)
        self._apply_xrange(self._t[0], self._t[-1])
        # markers: sequence of (orient, value[, text]); index i -> marker i+1
        for n, m in enumerate(markers or (), start=1):
            if m:
                orient, value, text = (tuple(m) + ("",))[:3]
                self._apply_marker(n, orient, float(value), str(text))
        # trace_markers: sequence of (mode, x[, trace]); mode 'x' | 'peak' | 'none'
        for n, m in enumerate(trace_markers or (), start=1):
            if m:
                mode, x, trace = (tuple(m) + (0,))[:3]
                self._apply_tmarker(n, str(mode), float(x), int(trace))

        self._timer = QtCore.QTimer(self.widget)
        self._timer.timeout.connect(self._refresh)
        self._apply_period(update_time)

    # ------------------------------------------------------------ streaming
    def work(self, input_items, output_items):
        n = len(input_items[0])
        s = self._size
        with self._lock:
            if n >= s:
                for i, x in enumerate(input_items):
                    self._buf[i] = x[-s:]
            else:
                self._buf[:, :-n] = self._buf[:, n:]   # scroll left
                for i, x in enumerate(input_items):
                    self._buf[i, -n:] = x
            self._fresh = True
        return n

    def _refresh(self):
        with self._lock:
            if not self._fresh:
                return
            data = self._buf.copy()
            t = self._t
            self._fresh = False
        k = 0
        for row in data:
            if self._complex:
                self._curves[k].setData(t, row.real)
                self._curves[k + 1].setData(t, row.imag)
                k += 2
            else:
                self._curves[k].setData(t, row)
                k += 1
        self._last = [c.yData for c in self._curves]
        self._update_tmarkers()

    # ------------------------------------------------------------ labels
    def _edit_label(self, orientation):
        axis = "x" if orientation == "bottom" else "y"
        text, units = self._labels[axis]
        cur = f"{text} [{units}]" if units else text
        new, ok = QtWidgets.QInputDialog.getText(
            self.widget, "Edit axis label",
            f"{axis.upper()} label  (use 'Label [units]' to set units):",
            text=cur)
        if ok:
            m = _UNITS_RE.match(new)
            if m:
                self._apply_label(axis, m.group(1), m.group(2))
            else:
                self._apply_label(axis, new, "")

    def _apply_label(self, axis, text, units):
        self._labels[axis] = [text, units]
        self._plot.setLabel("bottom" if axis == "x" else "left",
                            text, units=units or None)
        for n in list(getattr(self, "_markers", {})):
            self._update_marker_label(n)
        if hasattr(self, "_tmarkers"):
            self._update_tmarkers()

    # ------------------------------------------------------------ markers
    def _apply_marker(self, n, orient, value, text=""):
        o = _ORIENT.get(str(orient).lower())
        old = self._markers.pop(n, None)
        if old is not None and (o is None or old["orient"] != o):
            self._plot.removeItem(old["line"])
            old = None
        if o is None:              # "none"/"" removes the marker
            return
        if old is None:
            color = _MARKER_COLORS[(n - 1) % len(_MARKER_COLORS)]
            line = pg.InfiniteLine(
                pos=value, angle=0 if o == "h" else 90, movable=True,
                pen=pg.mkPen(color, width=2, style=QtCore.Qt.DotLine),
                hoverPen=pg.mkPen(color, width=3, style=QtCore.Qt.DotLine),
                label="", labelOpts={"color": color, "movable": True,
                                     "position": 0.55 if o == "h" else 0.9,
                                     "anchors": [(0, 1), (0, 1)] if o == "h"
                                     else [(0, 0.5), (0, 0.5)],
                                     "fill": (0, 0, 0, 160)})
            line.setZValue(10)
            line.sigPositionChanged.connect(lambda _l, n=n: self._update_marker_label(n))
            self._plot.addItem(line, ignoreBounds=True)
            old = {"line": line, "orient": o}
        old["text"] = text
        self._markers[n] = old
        old["line"].setValue(value)
        self._update_marker_label(n)

    def _update_marker_label(self, n):
        m = self._markers.get(n)
        if m is None:
            return
        units = self._labels["y" if m["orient"] == "h" else "x"][1]
        val = pg.siFormat(m["line"].value(), suffix=units) if units \
            else f"{m['line'].value():.4g}"
        txt = f"{m['text']}: {val}" if m["text"] else f"M{n}: {val}"
        m["line"].label.setFormat(txt.replace("{", "{{").replace("}", "}}"))

    def _add_marker_here(self, orient):
        (x0, x1), (y0, y1) = self._plot.getViewBox().viewRange()
        n = 1
        while n in self._markers:
            n += 1
        self._apply_marker(n, orient, (y0 + y1) / 2 if orient == "h" else (x0 + x1) / 2)

    def _apply_clear(self):
        for m in self._markers.values():
            self._plot.removeItem(m["line"])
        self._markers.clear()

    # ------------------------------------------------------------ trace markers
    def _apply_tmarker(self, n, mode, x=0.0, trace=0):
        mode = _TMODE.get(str(mode).lower())
        old = self._tmarkers.pop(n, None)
        if old is not None:
            self._plot.removeItem(old["line"])
            self._plot.removeItem(old["dot"])
        if mode is None:
            self._update_delta()
            return
        trace = int(min(max(trace, 0), len(self._curves) - 1))
        color = _TRACE_COLORS[(n - 1) % len(_TRACE_COLORS)]
        line = pg.InfiniteLine(
            pos=x, angle=90, movable=(mode == "x"),
            pen=pg.mkPen(color, width=1, style=QtCore.Qt.DashLine),
            hoverPen=pg.mkPen(color, width=2, style=QtCore.Qt.DashLine),
            label="", labelOpts={"color": color,
                                 "position": 0.04 + 0.13 * ((n - 1) % 4),
                                 "anchors": [(0, 1), (0, 1)],
                                 "fill": (0, 0, 0, 170)})
        dot = pg.ScatterPlotItem(size=11, symbol="d", pen=pg.mkPen("k"),
                                 brush=pg.mkBrush(*color))
        line.setZValue(11)
        dot.setZValue(12)
        self._plot.addItem(line, ignoreBounds=True)
        self._plot.addItem(dot, ignoreBounds=True)
        m = {"line": line, "dot": dot, "mode": mode, "trace": trace,
             "xy": (None, None)}
        self._tmarkers[n] = m
        line.sigPositionChanged.connect(lambda _l, n=n: self._update_tmarker(n))
        line.sigPositionChangeFinished.connect(lambda _l, n=n: self._snap_tmarker(n))
        self._update_tmarker(n)
        self._update_delta()

    def _sample_at(self, x):
        idx = int(round((x - self._x_start) / self._x_step))
        return min(max(idx, 0), self._size - 1)

    def _snap_tmarker(self, n):
        m = self._tmarkers.get(n)
        if m is not None and m["mode"] == "x":
            m["line"].setValue(float(self._t[self._sample_at(m["line"].value())]))

    def _update_tmarker(self, n):
        m = self._tmarkers.get(n)
        if m is None:
            return
        y = self._last[m["trace"]]
        if m["mode"] == "peak" and y is not None and len(y):
            idx = int(np.argmax(y))
            m["line"].blockSignals(True)
            m["line"].setValue(float(self._t[idx]))
            m["line"].blockSignals(False)
        else:
            idx = self._sample_at(m["line"].value())
        xv = float(self._t[idx])
        yv = float(y[idx]) if y is not None and idx < len(y) else None
        m["xy"] = (xv, yv)
        if yv is None:
            m["dot"].setData([], [])
        else:
            m["dot"].setData([xv], [yv])
        tag = f"T{n}" + (" peak" if m["mode"] == "peak" else "")
        txt = f"{tag}: {self._fmt('x', xv)}, {self._fmt('y', yv)}"
        m["line"].label.setFormat(txt.replace("{", "{{").replace("}", "}}"))

    def _update_tmarkers(self):
        for n in list(self._tmarkers):
            self._update_tmarker(n)
        self._update_delta()

    def _update_delta(self):
        d = self.trace_marker_delta()
        self._delta.setVisible(d is not None)
        if d is not None:
            self._delta.setText(f"T2 − T1:   ΔX = {self._fmt('x', d[0])}"
                                f"    ΔY = {self._fmt('y', d[1])}")

    def _fmt(self, axis, v):
        if v is None:
            return "--"
        units = self._labels[axis][1]
        return pg.siFormat(v, suffix=units) if units else f"{v:.4g}"

    def _add_tmarker_here(self, mode):
        (x0, x1), _ = self._plot.getViewBox().viewRange()
        n = 1
        while n in self._tmarkers:
            n += 1
        self._apply_tmarker(n, mode, (x0 + x1) / 2, 0)

    def _apply_tclear(self):
        for n in list(self._tmarkers):
            self._apply_tmarker(n, "none")

    def _apply_yrange(self, ymin, ymax):
        self._plot.setYRange(ymin, ymax, padding=0)

    def _apply_xrange(self, a, b):
        self._plot.setXRange(min(a, b), max(a, b), padding=0)

    def _make_x(self):
        return self._x_start + np.arange(self._size) * self._x_step

    def _apply_period(self, sec):
        self._timer.start(max(10, int(sec * 1000)))

    # ------------------------------------------------------------ public API
    # Safe to call from any thread (GRC callbacks, QT GUI Entry, etc.)
    def set_xlabel(self, text, units=""):
        self._bridge.label.emit("x", str(text), str(units))

    def set_ylabel(self, text, units=""):
        self._bridge.label.emit("y", str(text), str(units))

    def xlabel(self):
        return tuple(self._labels["x"])

    def ylabel(self):
        return tuple(self._labels["y"])

    def set_y_axis(self, ymin, ymax):
        self._bridge.yrange.emit(float(ymin), float(ymax))

    def set_update_time(self, sec):
        self._bridge.period.emit(float(sec))

    def set_x_axis(self, x_start, x_step):
        """Point n is plotted at x = x_start + n * x_step."""
        with self._lock:
            self._x_start, self._x_step = float(x_start), float(x_step)
            self._t = self._make_x()
            t0, t1 = self._t[0], self._t[-1]
            self._fresh = True
        self._bridge.xrange.emit(t0, t1)

    def set_x_start(self, x_start):
        self.set_x_axis(x_start, self._x_step)

    def set_x_step(self, x_step):
        self.set_x_axis(self._x_start, x_step)

    def x_axis(self):
        return (self._x_start, self._x_step)

    def set_marker(self, n, orient, value=0.0, text=""):
        """Place marker n: orient 'h' (constant Y) or 'v' (constant X);
        'none' or '' removes it. text is an optional callout label."""
        self._bridge.marker.emit(int(n), str(orient or ""), float(value), str(text))

    def remove_marker(self, n):
        self.set_marker(n, "none")

    def clear_markers(self):
        self._bridge.clear.emit()

    def marker(self, n):
        """(orient, value, text) for marker n, or None."""
        m = self._markers.get(n)
        return None if m is None else (m["orient"], m["line"].value(), m["text"])

    def set_trace_marker(self, n, mode, x=0.0, trace=0):
        """Trace marker n on curve `trace` (complex inputs: 2*i = Re, 2*i+1 = Im).
        mode 'x' reads the trace at X = x; 'peak' tracks the maximum;
        'none' or '' removes it."""
        self._bridge.tmarker.emit(int(n), str(mode or ""), float(x), int(trace))

    def remove_trace_marker(self, n):
        self.set_trace_marker(n, "none")

    def clear_trace_markers(self):
        self._bridge.tclear.emit()

    def trace_marker(self, n):
        """(x, y) currently read by trace marker n, or None."""
        m = self._tmarkers.get(n)
        return None if m is None else m["xy"]

    def trace_marker_delta(self):
        """(dx, dy) = marker 2 - marker 1, or None unless both have readings."""
        a, b = self.trace_marker(1), self.trace_marker(2)
        if a is None or b is None or None in a or None in b:
            return None
        return (b[0] - a[0], b[1] - a[1])

    def set_samp_rate(self, samp_rate):
        """Convenience for time plots: x_step = 1/samp_rate."""
        self.set_x_step(1.0 / float(samp_rate))

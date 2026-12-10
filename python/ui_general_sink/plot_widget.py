#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
GeneralPlot: a GNU Radio-agnostic Qt plot widget for gr-ui-general-sink.

It knows nothing about streams or vectors; a data source hands it one frame
(a list of y arrays, one per curve) at a time. It owns everything about the
view:
  * general X axis: point n at x = x_start + n*x_step
  * editable X/Y labels and units (GRC, callbacks, or double-click an axis;
    "Voltage [mV]" sets label and units)
  * markers: dotted horizontal (Y value) / vertical (X value) callout lines
  * trace markers: cursors that read (x, y) at a chosen X or at the peak,
    with T2 - T1 delta shown under the plot

All public setters are thread-safe (queued onto the Qt GUI thread).
Requires: pyqtgraph  (sudo apt install python3-pyqtgraph)
"""

import re
import threading

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

_UNITS_RE = re.compile(r"^(.*?)\s*\[(.*)\]\s*$")


def _si_ok(units):
    """SI prefixes make sense for V, Hz, s, m... but not for dB, degrees, %."""
    u = (units or "").strip().lower()
    return bool(u) and not (u.startswith("db") or u in ("deg", "°", "%", "rad", "ppm"))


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
    replot = QtCore.pyqtSignal()
    call = QtCore.pyqtSignal(object)            # run a callable in the GUI thread


_TRACE_COLORS = [(255, 255, 255), (255, 150, 40), (120, 200, 255), (200, 255, 80)]
_TMODE = {"x": "x", "at x": "x", "peak": "peak", "max": "peak"}


_MARKER_COLORS = [(255, 200, 0), (255, 80, 255), (80, 255, 120), (255, 255, 255)]
_ORIENT = {"h": "h", "horizontal": "h", "v": "v", "vertical": "v"}


class GeneralPlot(QtWidgets.QWidget):
    def __init__(self, curve_names=("Data 0",), size=1024, x_start=0.0,
                 x_step=1.0, name="", xlabel="Time", xunits="s",
                 ylabel="Amplitude", yunits="", ymin=-1.0, ymax=1.0,
                 autoscale=False, update_time=0.10, grid=True, markers=(),
                 trace_markers=(), source=None, parent=None):
        """source: callable returning a list of y arrays (one per curve) when
        there is a new frame, or None. Polled every update_time seconds."""
        super().__init__(parent)
        self._source = source
        self._lock = threading.Lock()
        self._size = int(size)
        self._x_start, self._x_step = float(x_start), float(x_step)
        self._t = self._make_x()
        self._labels = {"x": [xlabel, xunits], "y": [ylabel, yunits]}

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        axes = {o: _EditableAxis(o, self._edit_label) for o in ("bottom", "left")}
        self._plot = pg.PlotWidget(axisItems=axes, title=name or None)
        self._plot.showGrid(x=grid, y=grid, alpha=0.3)
        lay.addWidget(self._plot)
        self._delta = QtWidgets.QLabel()
        self._delta.setStyleSheet("font-family: monospace; padding: 2px 6px;")
        self._delta.setVisible(False)
        lay.addWidget(self._delta)
        self._lay = lay
        self._bar = None          # control bar, created on first add_button()

        curve_names = list(curve_names) or ["Data 0"]
        ncurves = len(curve_names)
        if ncurves > 1:
            self._plot.addLegend()
        self._curves = [
            self._plot.plot(pen=pg.mkPen(pg.intColor(k, hues=max(ncurves, 2)), width=1),
                            name=lbl)
            for k, lbl in enumerate(curve_names)]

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
        self._bridge.replot.connect(self._replot)
        self._bridge.call.connect(lambda fn: fn())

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

        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._apply_period(update_time)

    # ------------------------------------------------------------ data
    def _refresh(self):
        frame = self._source() if self._source is not None else None
        if frame is not None:
            self.set_frame(frame)

    def set_frame(self, ys):
        """Plot one frame: a list of y arrays, one per curve (GUI thread only)."""
        with self._lock:
            t = self._t
        for c, y in zip(self._curves, ys):
            c.setData(t[:len(y)], y)
        self._last = [c.yData for c in self._curves]
        self._update_tmarkers()

    # ------------------------------------------------------------ labels
    def _edit_label(self, orientation):
        axis = "x" if orientation == "bottom" else "y"
        text, units = self._labels[axis]
        cur = f"{text} [{units}]" if units else text
        new, ok = QtWidgets.QInputDialog.getText(
            self, "Edit axis label",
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
        ax = self._plot.getAxis("bottom" if axis == "x" else "left")
        ax.enableAutoSIPrefix(_si_ok(units))
        if units and not _si_ok(units):
            ax.setLabel(f"{text} ({units})")
        else:
            ax.setLabel(text, units=units or None)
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
            # marker 0 is reserved (the sink uses it for the trigger level)
            color = (180, 255, 0) if n == 0 else _MARKER_COLORS[(n - 1) % len(_MARKER_COLORS)]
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
        val = self._fmt("y" if m["orient"] == "h" else "x", m["line"].value())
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
        if _si_ok(units):
            return pg.siFormat(v, suffix=units)
        return f"{v:.4g} {units}".rstrip()

    def _add_tmarker_here(self, mode):
        (x0, x1), _ = self._plot.getViewBox().viewRange()
        n = 1
        while n in self._tmarkers:
            n += 1
        self._apply_tmarker(n, mode, (x0 + x1) / 2, 0)

    def _apply_tclear(self):
        for n in list(self._tmarkers):
            self._apply_tmarker(n, "none")

    def _replot(self):
        if any(y is not None for y in self._last):
            self.set_frame([y if y is not None else [] for y in self._last])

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
        self._bridge.xrange.emit(t0, t1)
        self._bridge.replot.emit()

    def set_x_start(self, x_start):
        self.set_x_axis(x_start, self._x_step)

    def set_x_step(self, x_step):
        self.set_x_axis(self._x_start, x_step)

    # ------------------------------------------------------------ extension hooks
    def call_in_gui(self, fn):
        """Run fn() in the Qt GUI thread (safe from any thread)."""
        self._bridge.call.emit(fn)

    def add_menu_action(self, text, callback):
        """Add an item to the plot's right-click menu (GUI thread)."""
        menu = self._plot.getViewBox().menu
        if not getattr(self, "_ext_sep", False):
            menu.addSeparator()
            self._ext_sep = True
        act = menu.addAction(text)
        act.triggered.connect(lambda _checked=False: callback())
        return act

    def add_menu_choice(self, title, options, current, callback):
        """Add a submenu of exclusive, checkable choices (GUI thread).
        options: [(label, value), ...]; callback(value) on selection.
        Returns select(value), which updates the check mark (GUI thread)."""
        menu = self._plot.getViewBox().menu
        if not getattr(self, "_ext_sep", False):
            menu.addSeparator()
            self._ext_sep = True
        sub = menu.addMenu(title)
        group = QtWidgets.QActionGroup(sub)
        group.setExclusive(True)
        acts = {}
        for label, value in options:
            a = sub.addAction(label)
            a.setCheckable(True)
            a.setChecked(value == current)
            a.triggered.connect(lambda _c=False, v=value: callback(v))
            group.addAction(a)
            acts[value] = a

        def select(value):
            if value in acts:
                acts[value].setChecked(True)
        return select

    def add_button(self, text, callback, tooltip=""):
        """Add a button to a control bar under the plot (GUI thread)."""
        if self._bar is None:
            self._bar = QtWidgets.QHBoxLayout()
            self._bar.setContentsMargins(6, 0, 6, 2)
            self._status = QtWidgets.QLabel()
            self._status.setStyleSheet("font-family: monospace;")
            self._bar.addWidget(self._status)
            self._bar.addStretch(1)
            self._lay.addLayout(self._bar)
        b = QtWidgets.QPushButton(text)
        b.setToolTip(tooltip)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _c=False: callback())
        self._bar.addWidget(b)
        return b

    def set_status(self, text):
        """Show text at the left of the control bar (safe from any thread)."""
        def apply():
            if self._bar is not None and self._status.text() != text:
                self._status.setText(text)
        self.call_in_gui(apply)

    def status(self):
        return self._status.text() if self._bar is not None else ""

    def marker_line(self, n):
        """The pyqtgraph InfiniteLine of marker n, or None (GUI thread)."""
        m = self._markers.get(n)
        return None if m is None else m["line"]

    def curve_names(self):
        return [c.name() for c in self._curves]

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
        """Trace marker n on curve number `trace` (legend order, from 0).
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

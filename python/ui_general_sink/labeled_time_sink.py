#!/usr/bin/env python3
"""
QT GUI Labeled Time Sink

A streaming (scrolling) sink, similar to QT GUI Time Sink, with a general X
axis (point n at x = x_start + n*x_step) and editable X/Y labels and units:
  * set in GRC properties (and live via callbacks, e.g. from a QT GUI Entry)
  * edited at runtime: double-click an axis, or right-click > "Edit X/Y label..."
    Type "Voltage [mV]" to set both the label and units.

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


class labeled_time_sink(gr.sync_block):
    def __init__(self, itype="float", size=1024, x_start=0.0, x_step=1.0,
                 name="",
                 xlabel="Time", xunits="s", ylabel="Amplitude", yunits="",
                 ymin=-1.0, ymax=1.0, autoscale=False, update_time=0.10,
                 grid=True, nconnections=1, samp_rate=None):
        # samp_rate is a convenience for time plots: x_step = 1/samp_rate
        if samp_rate:
            x_step = 1.0 / float(samp_rate)
        self._complex = (itype == "complex")
        dtype = np.complex64 if self._complex else np.float32
        nconnections = max(1, int(nconnections))
        gr.sync_block.__init__(self, name="Labeled Time Sink",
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

        self._bridge = _Bridge()
        self._bridge.label.connect(self._apply_label)
        self._bridge.yrange.connect(self._apply_yrange)
        self._bridge.period.connect(self._apply_period)
        self._bridge.xrange.connect(self._apply_xrange)

        self._apply_label("x", xlabel, xunits)
        self._apply_label("y", ylabel, yunits)
        if autoscale:
            self._plot.enableAutoRange(axis="y")
        else:
            self._apply_yrange(ymin, ymax)
        self._apply_xrange(self._t[0], self._t[-1])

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

    def set_samp_rate(self, samp_rate):
        """Convenience for time plots: x_step = 1/samp_rate."""
        self.set_x_step(1.0 / float(samp_rate))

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
from PyQt5 import QtCore, QtGui, QtWidgets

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


_TMODE = {"x": "x", "at x": "x", "peak": "peak", "max": "peak"}


_ORIENT = {"h": "h", "horizontal": "h", "v": "v", "vertical": "v"}

THEMES = ("auto", "light", "dark")

# Curve colors follow the stock GNU Radio Qt sinks (blue, red, green, black,
# cyan, magenta, yellow, dark red, dark green, dark blue); the dark theme uses
# brighter versions so they read on black.
_THEME = {
    "light": {
        "bg": (255, 255, 255), "fg": (0, 0, 0), "axis": (40, 40, 40),
        "curves": [(0, 0, 255), (255, 0, 0), (0, 128, 0), (0, 0, 0),
                   (0, 160, 160), (190, 0, 190), (200, 170, 0), (128, 0, 0),
                   (0, 100, 0), (0, 0, 128)],
        "markers": [(205, 125, 0), (190, 0, 190), (0, 140, 120), (90, 90, 90)],
        "trigger": (110, 160, 0),
        "traces": [(0, 0, 0), (120, 0, 180), (0, 120, 190), (0, 120, 60)],
        "label_fill": (255, 255, 255, 210), "dot_edge": (255, 255, 255),
        "status": {"stop": "#c02020", "ok": "#1a8a3a", "wait": "#a87000"},
    },
    "dark": {
        "bg": (0, 0, 0), "fg": (220, 220, 220), "axis": (160, 160, 160),
        "curves": [(90, 150, 255), (255, 70, 70), (80, 220, 80), (240, 240, 240),
                   (0, 220, 220), (255, 90, 255), (255, 230, 60), (200, 80, 80),
                   (80, 170, 80), (120, 120, 255)],
        "markers": [(255, 200, 0), (255, 80, 255), (80, 255, 120), (255, 255, 255)],
        "trigger": (180, 255, 0),
        "traces": [(255, 255, 255), (255, 150, 40), (120, 200, 255), (200, 255, 80)],
        "label_fill": (0, 0, 0, 160), "dot_edge": (0, 0, 0),
        "status": {"stop": "#e05050", "ok": "#50d070", "wait": "#e0c040"},
    },
}

# Side panel: palette-based, so it matches whatever Qt theme the flowgraph
# uses (plain, GNU Radio's dark.qss, a desktop dark mode...).
_PANEL_QSS_NATIVE = """
    QFrame#panel { border-left: 1px solid palette(mid); }
    QFrame#panel QGroupBox { border: 1px solid palette(mid);
        border-radius: 4px; margin-top: 14px; padding: 6px 4px 4px 4px; }
    QFrame#panel QGroupBox::title { subcontrol-origin: margin; left: 6px; }
    QFrame#panel QPushButton { padding: 4px 2px; }
    QFrame#panel QScrollArea { background: transparent; border: none; }
    QFrame#panel QWidget#panelBody { background: transparent; }
"""
# Explicit Dark theme: a dark panel even in a light window.
_PANEL_QSS_DARK = """
    QFrame#panel { background: #141414; border-left: 1px solid #333; }
    QFrame#panel QLabel, QFrame#panel QCheckBox { color: #ddd; }
    QFrame#panel QGroupBox { color: #999; border: 1px solid #333;
        border-radius: 4px; margin-top: 14px; padding: 6px 4px 4px 4px; }
    QFrame#panel QGroupBox::title { subcontrol-origin: margin; left: 6px; }
    QFrame#panel QPushButton { background: #2a2a2a; color: #eee;
        border: 1px solid #444; border-radius: 3px; padding: 4px 2px; }
    QFrame#panel QScrollArea { background: transparent; border: none; }
    QFrame#panel QWidget#panelBody { background: transparent; }
    QFrame#panel QPushButton:hover { background: #3a3a3a; }
    QFrame#panel QPushButton:pressed { background: #505050; }
"""
_FOLD_QSS_NATIVE = ("QToolButton { background: transparent; color: palette(button-text);"
                    " border: none; border-left: 1px solid palette(mid); }"
                    "QToolButton:hover { background: palette(midlight); }")
_FOLD_QSS_DARK = ("QToolButton { background: #1c1c1c; color: #aaa;"
                  " border: none; border-left: 1px solid #333; }"
                  "QToolButton:hover { background: #333; color: #fff; }")
_SPLIT_QSS_DARK = ("QSplitter::handle { background: #2a2a2a; }"
                   "QSplitter::handle:hover { background: #555; }")


class GeneralPlot(QtWidgets.QWidget):
    def __init__(self, curve_names=("Data 0",), size=1024, x_start=0.0,
                 x_step=1.0, name="", xlabel="Time", xunits="s",
                 ylabel="Amplitude", yunits="", ymin=-1.0, ymax=1.0,
                 autoscale=False, update_time=0.10, grid=True, markers=(),
                 trace_markers=(), source=None, panel=True,
                 panel_collapsed=False, theme="auto", parent=None):
        """source: callable returning a list of y arrays (one per curve) when
        there is a new frame, or None. Polled every update_time seconds.
        panel: show the side panel (controls, marker toggles and readouts);
        without it, readouts are drawn on the plot.
        panel_collapsed: start with the panel folded away.
        theme: 'auto' (match the window: white like the stock GNU Radio sinks,
        or dark under a dark Qt theme), 'light' or 'dark'."""
        super().__init__(parent)
        if theme not in THEMES:
            raise ValueError(f"theme must be one of {THEMES}, not {theme!r}")
        self._theme_req = theme
        self._theme = self._resolve_theme(self.palette())
        self._th = _THEME[self._theme]
        self._source = source
        self._lock = threading.Lock()
        self._size = int(size)
        self._x_start, self._x_step = float(x_start), float(x_step)
        self._t = self._make_x()
        self._labels = {"x": [xlabel, xunits], "y": [ylabel, yunits]}

        outer = QtWidgets.QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._split.setHandleWidth(4)
        outer.addWidget(self._split)
        left = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        self._split.addWidget(left)

        axes = {o: _EditableAxis(o, self._edit_label) for o in ("bottom", "left")}
        self._plot = pg.PlotWidget(axisItems=axes)
        self._title = name or ""
        self._plot.showGrid(x=grid, y=grid, alpha=0.3)
        lay.addWidget(self._plot)
        self._lay = lay
        self._bar = None          # bottom control bar (only without the panel)
        self._rows = {}           # ("m"|"t", n) -> {"widget", "check", "value"}
        self._hidden = set()      # ("m"|"t", n) markers switched off
        self._has_panel = bool(panel)
        self._inline = not panel  # draw readouts on the plot
        self._build_panel()
        if panel:
            # room for the panel's controls and a few marker rows without
            # scrolling; GRC's grid otherwise squeezes the plot
            self.setMinimumHeight(360)
            self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                               QtWidgets.QSizePolicy.Expanding)
        if panel and panel_collapsed:
            self._apply_collapsed(True)

        curve_names = list(curve_names) or ["Data 0"]
        ncurves = len(curve_names)
        if ncurves > 1:
            self._plot.addLegend(offset=(-10, 10), labelTextColor=self._th["fg"],
                                 brush=pg.mkBrush(*self._th["label_fill"]))
        self._curves = [
            self._plot.plot(pen=pg.mkPen(self._curve_color(k), width=1),
                            name=lbl)
            for k, lbl in enumerate(curve_names)]
        self._apply_theme()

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

    # ------------------------------------------------------------ theme
    def _resolve_theme(self, palette):
        if self._theme_req != "auto":
            return self._theme_req
        return "dark" if palette.color(QtGui.QPalette.Window).lightness() < 128 else "light"

    def _curve_color(self, k):
        c = self._th["curves"]
        return c[k % len(c)]

    def _marker_color(self, n):
        if n == 0:                          # reserved: the sink's trigger line
            return self._th["trigger"]
        c = self._th["markers"]
        return c[(n - 1) % len(c)]

    def _trace_color(self, n):
        c = self._th["traces"]
        return c[(n - 1) % len(c)]

    def theme(self):
        """The theme in use: 'light' or 'dark'."""
        return self._theme

    def showEvent(self, ev):
        # A Qt style sheet (e.g. GNU Radio's dark.qss) is only reflected in
        # the palette once the widget is polished, so 'auto' re-checks here.
        super().showEvent(ev)
        if self._theme_req == "auto":
            t = self._resolve_theme(self.palette())
            if t != self._theme:
                self._theme, self._th = t, _THEME[t]
                self._apply_theme()

    def _apply_theme(self):
        th = self._th
        self._plot.setBackground(th["bg"])
        for name in ("left", "bottom"):
            ax = self._plot.getAxis(name)
            ax.setPen(pg.mkPen(th["axis"]))
            ax.setTextPen(pg.mkPen(th["fg"]))
        for axis, (text, units) in self._labels.items():
            self._apply_label(axis, text, units)
        self._plot.setTitle(self._title or None, color=th["fg"], bold=True, size="11pt")
        legend = self._plot.plotItem.legend
        if legend is not None:
            legend.setLabelTextColor(th["fg"])
            legend.setBrush(pg.mkBrush(*th["label_fill"]))
            for _sample, label in legend.items:
                label.setText(label.text, color=th["fg"])
        for k, c in enumerate(self._curves):
            c.setPen(pg.mkPen(self._curve_color(k), width=1))
        for n, m in getattr(self, "_markers", {}).items():
            self._recolor_line(m, self._marker_color(n), QtCore.Qt.DotLine, 2)
            self._update_marker_label(n)
        for n, m in getattr(self, "_tmarkers", {}).items():
            self._recolor_line(m, self._trace_color(n), QtCore.Qt.DashLine, 1)
            m["dot"].setBrush(pg.mkBrush(*m["color"]))
            m["dot"].setPen(pg.mkPen(th["dot_edge"]))
            self._update_tmarker(n)
        dark_panel = self._theme_req == "dark"
        self._panel.setStyleSheet(_PANEL_QSS_DARK if dark_panel else _PANEL_QSS_NATIVE)
        self._fold.setStyleSheet(_FOLD_QSS_DARK if dark_panel else _FOLD_QSS_NATIVE)
        self._split.setStyleSheet(_SPLIT_QSS_DARK if dark_panel else "")
        for key, row in self._rows.items():
            self._style_check(row["check"], self._items_color(key))
        if self._has_panel and self._status.text():
            text = self._status.text()
            self._status.setText("")
            self.set_status(text)

    def _recolor_line(self, m, color, style, width):
        m["color"] = color
        line = m["line"]
        line.setPen(pg.mkPen(color, width=width, style=style))
        line.setHoverPen(pg.mkPen(color, width=width + 1, style=style))
        line.label.setColor(color)
        line.label.fill = pg.mkBrush(*self._th["label_fill"])
        line.label.update()

    def _items_color(self, key):
        kind, n = key
        return self._marker_color(n) if kind == "m" else self._trace_color(n)

    @staticmethod
    def _style_check(cb, color):
        c = "rgb(%d,%d,%d)" % tuple(color[:3])
        cb.setStyleSheet(
            "QCheckBox { color: %s; font-weight: bold; }"
            "QCheckBox::indicator { width: 10px; height: 10px; border-radius: 2px;"
            " border: 1px solid %s; background: transparent; }"
            "QCheckBox::indicator:checked { background: %s; }" % (c, c, c))

    # ------------------------------------------------------------ side panel
    PANEL_WIDTH = 200
    _STRIP = 16

    def _build_panel(self):
        mono = "font-family: monospace;"
        # right side of the splitter: [collapse strip | panel]
        self._side = QtWidgets.QWidget()
        sl = QtWidgets.QHBoxLayout(self._side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self._fold = QtWidgets.QToolButton()
        self._fold.setText("\u25b6")
        self._fold.setToolTip("Collapse / expand the side panel")
        self._fold.setFixedWidth(self._STRIP)
        self._fold.setSizePolicy(QtWidgets.QSizePolicy.Fixed,
                                 QtWidgets.QSizePolicy.Expanding)
        self._fold.clicked.connect(lambda: self._apply_collapsed(not self._collapsed))
        sl.addWidget(self._fold)
        self._collapsed = False
        self._panel = QtWidgets.QFrame()
        self._panel.setObjectName("panel")
        self._panel.setMinimumWidth(150)
        self._panel.setMaximumWidth(420)
        sl.addWidget(self._panel)
        # the panel body scrolls, so it never forces the plot taller
        frame_lay = QtWidgets.QVBoxLayout(self._panel)
        frame_lay.setContentsMargins(0, 0, 0, 0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        body = QtWidgets.QWidget()
        body.setObjectName("panelBody")
        scroll.setWidget(body)
        frame_lay.addWidget(scroll)
        pl = QtWidgets.QVBoxLayout(body)
        pl.setContentsMargins(8, 4, 8, 8)

        # run controls (filled by add_button)
        self._ctl_box = QtWidgets.QGroupBox("Run control")
        cl = QtWidgets.QVBoxLayout(self._ctl_box)
        self._status = QtWidgets.QLabel()
        self._status.setAlignment(QtCore.Qt.AlignCenter)
        self._status.setStyleSheet(mono + "font-weight: bold; padding: 3px;")
        cl.addWidget(self._status)
        self._ctl_lay = QtWidgets.QHBoxLayout()   # Run | Single | Stop in one row
        self._ctl_lay.setSpacing(4)
        cl.addLayout(self._ctl_lay)
        self._ctl_box.setVisible(False)
        pl.addWidget(self._ctl_box)

        # markers: one row per marker, with an on/off box and its readout
        self._mk_box = QtWidgets.QGroupBox("Markers")
        ml = QtWidgets.QVBoxLayout(self._mk_box)
        ml.setSpacing(2)
        self._rows_lay = QtWidgets.QVBoxLayout()
        self._rows_lay.setSpacing(4)
        ml.addLayout(self._rows_lay)
        self._no_markers = QtWidgets.QLabel("none (right-click plot to add)")
        self._no_markers.setStyleSheet("color: gray; font-style: italic;")
        self._no_markers.setWordWrap(True)
        ml.addWidget(self._no_markers)
        self._inline_box = QtWidgets.QCheckBox("Values on plot")
        self._inline_box.setStyleSheet("color: gray; margin-top: 4px;")
        self._inline_box.toggled.connect(self.set_values_on_plot)
        ml.addWidget(self._inline_box)
        pl.addWidget(self._mk_box)

        # delta between trace markers
        self._delta_box = QtWidgets.QGroupBox("T2 \u2212 T1")
        dl = QtWidgets.QVBoxLayout(self._delta_box)
        self._delta = QtWidgets.QLabel()
        self._delta.setStyleSheet(mono + "font-size: 11px;")
        dl.addWidget(self._delta)
        self._delta_box.setVisible(False)
        pl.addWidget(self._delta_box)
        pl.addStretch(1)

        self._split.addWidget(self._side)
        self._split.setStretchFactor(0, 1)
        self._split.setStretchFactor(1, 0)
        self._split.setCollapsible(0, False)
        self._split.setCollapsible(1, False)
        self._split.setSizes([10000, self.PANEL_WIDTH + self._STRIP])
        self._panel_w = self.PANEL_WIDTH + self._STRIP
        if not self._has_panel:
            self._side.setVisible(False)
            # keep a delta line under the plot instead
            self._delta = QtWidgets.QLabel()
            self._delta.setStyleSheet(mono + "padding: 2px 6px;")
            self._delta.setVisible(False)
            self._lay.addWidget(self._delta)

    def _apply_collapsed(self, on):
        if not self._has_panel or bool(on) == self._collapsed:
            return
        self._collapsed = bool(on)
        if on:
            self._panel_w = max(self._split.sizes()[1], 150 + self._STRIP)
            self._panel.setVisible(False)
            self._side.setMaximumWidth(self._STRIP)
            self._fold.setText("\u25c0")
            total = sum(self._split.sizes())
            self._split.setSizes([max(total - self._STRIP, 1), self._STRIP])
        else:
            self._side.setMaximumWidth(16777215)
            self._panel.setVisible(True)
            self._fold.setText("\u25b6")
            total = sum(self._split.sizes())
            self._split.setSizes([max(total - self._panel_w, 1), self._panel_w])

    def _row(self, kind, n, color):
        key = (kind, n)
        row = self._rows.get(key)
        if row is None:
            w = QtWidgets.QWidget()
            v = QtWidgets.QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(0)
            cb = QtWidgets.QCheckBox()
            cb.setChecked(key not in self._hidden)
            self._style_check(cb, color)
            cb.toggled.connect(lambda on, k=key: self._set_visible(k, on))
            val = QtWidgets.QLabel()
            val.setStyleSheet("font-family: monospace; font-size: 11px; padding-left: 18px;")
            val.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            for wdg in (cb, val):          # rows never widen the panel
                wdg.setMinimumWidth(1)
                wdg.setSizePolicy(QtWidgets.QSizePolicy.Ignored,
                                  QtWidgets.QSizePolicy.Fixed)
            v.addWidget(cb)
            v.addWidget(val)
            row = {"widget": w, "check": cb, "value": val}
            self._rows[key] = row
            self._layout_rows()
        return row

    def _layout_rows(self):
        for row in self._rows.values():
            self._rows_lay.removeWidget(row["widget"])
        # trigger line first, then M1.., then T1..
        for key in sorted(self._rows, key=lambda k: (k[0] != "m", k[1])):
            self._rows_lay.addWidget(self._rows[key]["widget"])
        self._no_markers.setVisible(not self._rows)

    def _drop_row(self, kind, n):
        row = self._rows.pop((kind, n), None)
        if row is not None:
            self._rows_lay.removeWidget(row["widget"])
            row["widget"].deleteLater()
            self._layout_rows()

    def _set_row(self, kind, n, color, title, value):
        if not self._has_panel:
            return
        row = self._row(kind, n, color)
        if row["check"].text() != title:
            row["check"].setText(title)
        row["value"].setText(value)

    def _items(self, key):
        kind, n = key
        m = (self._markers if kind == "m" else self._tmarkers).get(n)
        if m is None:
            return []
        return [m["line"]] + ([m["dot"]] if "dot" in m else [])

    def _set_visible(self, key, on):
        if on:
            self._hidden.discard(key)
        else:
            self._hidden.add(key)
        for it in self._items(key):
            it.setVisible(on)
        row = self._rows.get(key)
        if row is not None and row["check"].isChecked() != on:
            row["check"].blockSignals(True)
            row["check"].setChecked(on)
            row["check"].blockSignals(False)
        self._update_delta()

    def _label_text(self, text):
        return text.replace("{", "{{").replace("}", "}}")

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
        style = {"font-weight": "bold", "color": "#%02x%02x%02x" % tuple(self._th["fg"])}
        if units and not _si_ok(units):
            ax.setLabel(f"{text} ({units})", **style)
        else:
            ax.setLabel(text, units=units or None, **style)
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
            self._drop_row("m", n)
            return
        if old is None:
            # marker 0 is reserved (the sink uses it for the trigger level)
            color = self._marker_color(n)
            line = pg.InfiniteLine(
                pos=value, angle=0 if o == "h" else 90, movable=True,
                pen=pg.mkPen(color, width=2, style=QtCore.Qt.DotLine),
                hoverPen=pg.mkPen(color, width=3, style=QtCore.Qt.DotLine),
                label="", labelOpts={"color": color, "movable": True,
                                     "position": 0.55 if o == "h" else 0.9,
                                     "anchors": [(0, 1), (0, 1)] if o == "h"
                                     else [(0, 0.5), (0, 0.5)],
                                     "fill": self._th["label_fill"]})
            line.setZValue(10)
            line.sigPositionChanged.connect(lambda _l, n=n: self._update_marker_label(n))
            self._plot.addItem(line, ignoreBounds=True)
            old = {"line": line, "orient": o}
        old["text"] = text
        old["color"] = self._marker_color(n)
        self._markers[n] = old
        old["line"].setVisible(("m", n) not in self._hidden)
        old["line"].setValue(value)
        self._update_marker_label(n)

    def _update_marker_label(self, n):
        m = self._markers.get(n)
        if m is None:
            return
        val = self._fmt("y" if m["orient"] == "h" else "x", m["line"].value())
        tag = m["text"] or f"M{n}"
        txt = f"{tag}: {val}" if self._inline else tag
        m["line"].label.setFormat(self._label_text(txt))
        axis = "Y" if m["orient"] == "h" else "X"
        title = tag if n == 0 or not m["text"] else f"M{n} {tag}"
        self._set_row("m", n, m["color"], title, f"{axis} = {val}")

    def _add_marker_here(self, orient):
        (x0, x1), (y0, y1) = self._plot.getViewBox().viewRange()
        n = 1
        while n in self._markers:
            n += 1
        self._apply_marker(n, orient, (y0 + y1) / 2 if orient == "h" else (x0 + x1) / 2)

    def _apply_clear(self):
        for n, m in list(self._markers.items()):
            self._plot.removeItem(m["line"])
            self._drop_row("m", n)
        self._markers.clear()

    # ------------------------------------------------------------ trace markers
    def _apply_tmarker(self, n, mode, x=0.0, trace=0):
        mode = _TMODE.get(str(mode).lower())
        old = self._tmarkers.pop(n, None)
        if old is not None:
            self._plot.removeItem(old["line"])
            self._plot.removeItem(old["dot"])
        if mode is None:
            self._drop_row("t", n)
            self._update_delta()
            return
        trace = int(min(max(trace, 0), len(self._curves) - 1))
        color = self._trace_color(n)
        line = pg.InfiniteLine(
            pos=x, angle=90, movable=(mode == "x"),
            pen=pg.mkPen(color, width=1, style=QtCore.Qt.DashLine),
            hoverPen=pg.mkPen(color, width=2, style=QtCore.Qt.DashLine),
            label="", labelOpts={"color": color,
                                 "position": 0.04 + 0.13 * ((n - 1) % 4),
                                 "anchors": [(0, 1), (0, 1)],
                                 "fill": self._th["label_fill"]})
        dot = pg.ScatterPlotItem(size=11, symbol="d", pen=pg.mkPen(self._th["dot_edge"]),
                                 brush=pg.mkBrush(*color))
        line.setZValue(11)
        dot.setZValue(12)
        self._plot.addItem(line, ignoreBounds=True)
        self._plot.addItem(dot, ignoreBounds=True)
        m = {"line": line, "dot": dot, "mode": mode, "trace": trace,
             "xy": (None, None), "color": color}
        self._tmarkers[n] = m
        on = ("t", n) not in self._hidden
        line.setVisible(on)
        dot.setVisible(on)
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
        xs, ys = self._fmt('x', xv), self._fmt('y', yv)
        txt = f"{tag}: {xs}, {ys}" if self._inline else tag
        m["line"].label.setFormat(self._label_text(txt))
        names = self.curve_names()
        on = f"on {names[m['trace']]}\n" if len(names) > 1 else ""
        self._set_row("t", n, m["color"], tag, f"{on}X = {xs}\nY = {ys}")

    def _update_tmarkers(self):
        for n in list(self._tmarkers):
            self._update_tmarker(n)
        self._update_delta()

    def _update_delta(self):
        d = self.trace_marker_delta()
        if d is not None and ({("t", 1), ("t", 2)} & self._hidden):
            d = None                       # a hidden cursor: no delta
        if self._has_panel:
            self._delta_box.setVisible(d is not None)
            if d is not None:
                self._delta.setText(f"\u0394X = {self._fmt('x', d[0])}\n"
                                    f"\u0394Y = {self._fmt('y', d[1])}")
        else:
            self._delta.setVisible(d is not None)
            if d is not None:
                self._delta.setText(f"T2 \u2212 T1:   \u0394X = {self._fmt('x', d[0])}"
                                    f"    \u0394Y = {self._fmt('y', d[1])}")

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
        """Add a button to the Run control section of the side panel, or to a
        bar under the plot when there is no panel (GUI thread)."""
        if self._has_panel:
            self._ctl_box.setVisible(True)
            b = QtWidgets.QPushButton(text)
            b.setToolTip(tooltip)
            b.setAutoDefault(False)
            b.setMinimumWidth(36)          # let the row shrink with the panel
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                            QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _c=False: callback())
            self._ctl_lay.addWidget(b)
            return b
        if self._bar is None:
            self._bar = QtWidgets.QHBoxLayout()
            self._bar.setContentsMargins(6, 0, 6, 2)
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
        st = self._th["status"]
        color = (st["stop"] if text.startswith("STOP") else
                 st["ok"] if text.startswith(("RUN", "TRIG")) else st["wait"])

        def apply():
            if self._status.text() != text:
                self._status.setText(text)
                self._status.setStyleSheet(
                    "font-family: monospace; font-weight: bold; padding: 3px; color: %s;" % color)
        self.call_in_gui(apply)

    def status(self):
        return self._status.text()

    def set_panel_collapsed(self, on=True):
        """Fold the side panel away (True) or open it (safe from any thread)."""
        self.call_in_gui(lambda: self._apply_collapsed(bool(on)))

    def panel_collapsed(self):
        return self._collapsed

    def set_values_on_plot(self, on):
        """Draw marker readouts on the plot as well as in the panel."""
        def apply():
            self._inline = bool(on) or not self._has_panel
            if self._has_panel and self._inline_box.isChecked() != bool(on):
                self._inline_box.blockSignals(True)
                self._inline_box.setChecked(bool(on))
                self._inline_box.blockSignals(False)
            for n in list(self._markers):
                self._update_marker_label(n)
            self._update_tmarkers()
        self.call_in_gui(apply)

    def set_marker_visible(self, n, on=True):
        """Show or hide marker n without removing it (safe from any thread)."""
        self.call_in_gui(lambda: self._set_visible(("m", int(n)), bool(on)))

    def set_trace_marker_visible(self, n, on=True):
        """Show or hide trace marker n without removing it (safe from any thread)."""
        self.call_in_gui(lambda: self._set_visible(("t", int(n)), bool(on)))

    def marker_visible(self, n):
        return ("m", n) not in self._hidden

    def trace_marker_visible(self, n):
        return ("t", n) not in self._hidden

    def readout(self, kind, n):
        """Panel readout text for marker ('m', n) or trace marker ('t', n)."""
        row = self._rows.get((kind, n))
        return None if row is None else row["value"].text()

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

#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
ViewModel: everything a General Sink display needs to draw, with no GUI
toolkit involved (pure Python + numpy).

It is the single source of truth shared by every front end (the Qt widget
today, the web display later):

  * X axis (x_start, x_step, size), labels and units, Y range / autoscale
  * the latest frame (one y array per curve) with a sequence number
  * markers: n -> orient 'h'/'v', value, text, visible (0 = trigger level)
  * trace markers (cursors): n -> mode 'x'/'peak', x, trace, visible, and
    the (x, y) they currently read
  * readout text (SI formatting, no prefixes for dB/deg/%), T2 - T1 delta
  * status text and display update period

Front ends call the setters (from any thread) and subscribe() to change
events. Listeners are called in the thread that made the change; a GUI front
end must hand the event over to its own thread.

Events (name, data):
  "labels"  axis 'x' | 'y'      "xaxis"   None      "yrange"  None
  "marker"  n                   "tmarker" n         "frame"   seq
  "status"  text                "period"  seconds   "setting" key
"""

import math
import threading
import weakref

import numpy as np

_ORIENT = {"h": "h", "horizontal": "h", "v": "v", "vertical": "v"}
_TMODE = {"x": "x", "at x": "x", "peak": "peak", "max": "peak"}
_SI_PREFIXES = "yzafpnµm kMGTPEZY"


def si_ok(units):
    """SI prefixes make sense for V, Hz, s, m... but not for dB, degrees, %."""
    u = (units or "").strip().lower()
    return bool(u) and not (u.startswith("db") or u in ("deg", "°", "%", "rad", "ppm"))


def si_format(x, suffix="", precision=3):
    """Format like pyqtgraph.siFormat: 0.0005 V -> '500 µV'."""
    if x == 0 or abs(x) < 1e-25 or not math.isfinite(x):
        m = 0
    else:
        m = int(min(max(math.floor(math.log(abs(x)) / math.log(1000)), -9), 9))
    if m == 0:
        pref, p = " ", 1.0
    elif m < -8 or m > 8:
        pref, p = "e%d" % (m * 3), 0.001 ** m
    else:
        pref, p = " " + _SI_PREFIXES[m + 8], 0.001 ** m
    return ("%." + str(precision) + "g%s%s") % (x * p, pref, suffix)


class ViewModel:
    def __init__(self, curve_names=("Data 0",), size=1024, x_start=0.0,
                 x_step=1.0, name="", xlabel="Time", xunits="s",
                 ylabel="Amplitude", yunits="", ymin=-1.0, ymax=1.0,
                 autoscale=False, update_time=0.10, markers=(),
                 trace_markers=()):
        self._lock = threading.RLock()
        self._listeners = []
        self.name = name or ""
        self._curve_names = list(curve_names) or ["Data 0"]
        self._size = int(size)
        self._x_start, self._x_step = float(x_start), float(x_step)
        self._t = self._make_x()
        self._labels = {"x": [str(xlabel), str(xunits)], "y": [str(ylabel), str(yunits)]}
        self._yrange = (float(ymin), float(ymax))
        self._autoscale = bool(autoscale)
        self._update_time = float(update_time)
        self._frame = [None] * len(self._curve_names)
        self._seq = 0
        self._markers = {}     # n -> {"orient", "value", "text", "visible"}
        self._tmarkers = {}    # n -> {"mode", "x", "trace", "visible", "xy"}
        self._status = ""
        self._settings = {}    # block settings shown by front ends (trace/trigger mode)
        # markers: sequence of (orient, value[, text]); index i -> marker i+1
        for n, m in enumerate(markers or (), start=1):
            if m:
                orient, value, text = (tuple(m) + ("",))[:3]
                self.set_marker(n, orient, float(value), str(text))
        # trace_markers: sequence of (mode, x[, trace]); mode 'x' | 'peak' | 'none'
        for n, m in enumerate(trace_markers or (), start=1):
            if m:
                mode, x, trace = (tuple(m) + (0,))[:3]
                self.set_trace_marker(n, str(mode), float(x), int(trace))

    # ------------------------------------------------------------ events
    def subscribe(self, fn):
        """fn(event, data) is called after every change. A bound method is
        held weakly, so the model never keeps a front end alive."""
        ref = weakref.WeakMethod(fn) if hasattr(fn, "__self__") else (lambda f=fn: f)
        with self._lock:
            self._listeners.append(ref)

    def unsubscribe(self, fn):
        with self._lock:
            self._listeners = [r for r in self._listeners if r() not in (None, fn)]

    def _emit(self, event, data=None):
        dead = False
        for ref in list(self._listeners):
            fn = ref()
            if fn is None:
                dead = True
                continue
            fn(event, data)
        if dead:
            with self._lock:
                self._listeners = [r for r in self._listeners if r() is not None]

    # ------------------------------------------------------------ axes & labels
    def _make_x(self):
        return self._x_start + np.arange(self._size) * self._x_step

    @property
    def size(self):
        return self._size

    @property
    def t(self):
        """X value of every point (numpy array)."""
        return self._t

    def curve_names(self):
        return list(self._curve_names)

    def set_xlabel(self, text, units=""):
        with self._lock:
            self._labels["x"] = [str(text), str(units)]
        self._emit("labels", "x")

    def set_ylabel(self, text, units=""):
        with self._lock:
            self._labels["y"] = [str(text), str(units)]
        self._emit("labels", "y")

    def xlabel(self):
        return tuple(self._labels["x"])

    def ylabel(self):
        return tuple(self._labels["y"])

    def set_x_axis(self, x_start, x_step):
        """Point n is plotted at x = x_start + n * x_step."""
        with self._lock:
            self._x_start, self._x_step = float(x_start), float(x_step)
            self._t = self._make_x()
            self._update_readouts()
        self._emit("xaxis")
        for n in list(self._tmarkers):
            self._emit("tmarker", n)

    def set_x_start(self, x_start):
        self.set_x_axis(x_start, self._x_step)

    def set_x_step(self, x_step):
        self.set_x_axis(self._x_start, x_step)

    def set_samp_rate(self, samp_rate):
        """Convenience for time plots: x_step = 1/samp_rate."""
        self.set_x_step(1.0 / float(samp_rate))

    def x_axis(self):
        return (self._x_start, self._x_step)

    def x_range(self):
        t = self._t
        return (float(min(t[0], t[-1])), float(max(t[0], t[-1])))

    def set_y_axis(self, ymin, ymax):
        with self._lock:
            self._yrange = (float(ymin), float(ymax))
            self._autoscale = False
        self._emit("yrange")

    def y_axis(self):
        return self._yrange

    def autoscale(self):
        return self._autoscale

    def set_update_time(self, sec):
        with self._lock:
            self._update_time = float(sec)
        self._emit("period", self._update_time)

    def update_time(self):
        return self._update_time

    # ------------------------------------------------------------ frames
    def set_frame(self, ys):
        """Store one frame (a list of y arrays, one per curve) and update the
        cursor readouts. Notifies 'frame' with the new sequence number."""
        with self._lock:
            ys = list(ys)
            self._frame = [None if y is None else np.asarray(y) for y in ys] + \
                [None] * (len(self._curve_names) - len(ys))
            self._seq += 1
            seq = self._seq
            self._update_readouts()
        self._emit("frame", seq)

    def frame(self):
        """(seq, [y arrays]) of the latest frame."""
        with self._lock:
            return self._seq, list(self._frame)

    # ------------------------------------------------------------ formatting
    def fmt(self, axis, v):
        """Readout text for value v on axis 'x' or 'y'."""
        if v is None:
            return "--"
        units = self._labels[axis][1]
        if si_ok(units):
            return si_format(v, suffix=units)
        return f"{v:.4g} {units}".rstrip()

    def sample_at(self, x):
        """Index of the point nearest to X = x."""
        idx = int(round((x - self._x_start) / self._x_step))
        return min(max(idx, 0), self._size - 1)

    def snap_x(self, x):
        return float(self._t[self.sample_at(x)])

    # ------------------------------------------------------------ markers
    def set_marker(self, n, orient, value=0.0, text=""):
        """Place marker n: orient 'h' (constant Y) or 'v' (constant X);
        'none' or '' removes it. text is an optional callout label."""
        n = int(n)
        o = _ORIENT.get(str(orient or "").lower())
        with self._lock:
            if o is None:
                if self._markers.pop(n, None) is None:
                    return
            else:
                old = self._markers.get(n)
                self._markers[n] = {"orient": o, "value": float(value),
                                    "text": str(text),
                                    "visible": True if old is None else old["visible"]}
        self._emit("marker", n)

    def move_marker(self, n, value):
        """Change only the value of marker n (e.g. while it is dragged)."""
        n = int(n)
        with self._lock:
            m = self._markers.get(n)
            if m is None or m["value"] == float(value):
                return
            m["value"] = float(value)
        self._emit("marker", n)

    def remove_marker(self, n):
        self.set_marker(n, "none")

    def clear_markers(self):
        with self._lock:
            gone = list(self._markers)
            self._markers.clear()
        for n in gone:
            self._emit("marker", n)

    def marker(self, n):
        """(orient, value, text) for marker n, or None."""
        m = self._markers.get(n)
        return None if m is None else (m["orient"], m["value"], m["text"])

    def marker_state(self, n):
        """Full state dict of marker n (a copy), or None."""
        m = self._markers.get(n)
        return None if m is None else dict(m)

    def markers(self):
        return sorted(self._markers)

    def free_marker(self):
        n = 1
        while n in self._markers:
            n += 1
        return n

    def set_marker_visible(self, n, on=True):
        """Show or hide marker n without removing it."""
        n = int(n)
        with self._lock:
            m = self._markers.get(n)
            if m is None or m["visible"] == bool(on):
                return
            m["visible"] = bool(on)
        self._emit("marker", n)

    def marker_visible(self, n):
        m = self._markers.get(n)
        return True if m is None else m["visible"]

    def marker_tag(self, n):
        m = self._markers[n]
        return m["text"] or f"M{n}"

    def marker_title(self, n):
        m = self._markers[n]
        tag = self.marker_tag(n)
        return tag if n == 0 or not m["text"] else f"M{n} {tag}"

    def marker_value_text(self, n):
        m = self._markers[n]
        return self.fmt("y" if m["orient"] == "h" else "x", m["value"])

    # ------------------------------------------------------------ trace markers
    def set_trace_marker(self, n, mode, x=0.0, trace=0):
        """Trace marker n on curve number `trace` (legend order, from 0).
        mode 'x' reads the trace at X = x; 'peak' tracks the maximum;
        'none' or '' removes it."""
        n = int(n)
        mode = _TMODE.get(str(mode or "").lower())
        with self._lock:
            if mode is None:
                if self._tmarkers.pop(n, None) is None:
                    return
            else:
                old = self._tmarkers.get(n)
                trace = int(min(max(int(trace), 0), len(self._curve_names) - 1))
                self._tmarkers[n] = {"mode": mode, "x": float(x), "trace": trace,
                                     "visible": True if old is None else old["visible"],
                                     "xy": (None, None)}
                self._update_readout(n)
        self._emit("tmarker", n)

    def move_trace_marker(self, n, x, snap=False):
        """Move an 'x' cursor (e.g. while dragging); snap to the nearest
        sample when the drag ends."""
        n = int(n)
        with self._lock:
            m = self._tmarkers.get(n)
            if m is None or m["mode"] != "x":
                return
            m["x"] = self.snap_x(x) if snap else float(x)
            self._update_readout(n)
        self._emit("tmarker", n)

    def remove_trace_marker(self, n):
        self.set_trace_marker(n, "none")

    def clear_trace_markers(self):
        with self._lock:
            gone = list(self._tmarkers)
            self._tmarkers.clear()
        for n in gone:
            self._emit("tmarker", n)

    def trace_marker(self, n):
        """(x, y) currently read by trace marker n, or None."""
        m = self._tmarkers.get(n)
        return None if m is None else m["xy"]

    def trace_marker_state(self, n):
        m = self._tmarkers.get(n)
        return None if m is None else dict(m)

    def trace_markers(self):
        return sorted(self._tmarkers)

    def free_trace_marker(self):
        n = 1
        while n in self._tmarkers:
            n += 1
        return n

    def set_trace_marker_visible(self, n, on=True):
        """Show or hide trace marker n without removing it."""
        n = int(n)
        with self._lock:
            m = self._tmarkers.get(n)
            if m is None or m["visible"] == bool(on):
                return
            m["visible"] = bool(on)
        self._emit("tmarker", n)

    def trace_marker_visible(self, n):
        m = self._tmarkers.get(n)
        return True if m is None else m["visible"]

    def trace_marker_delta(self):
        """(dx, dy) = marker 2 - marker 1, or None unless both have readings."""
        a, b = self.trace_marker(1), self.trace_marker(2)
        if a is None or b is None or None in a or None in b:
            return None
        return (b[0] - a[0], b[1] - a[1])

    def visible_delta(self):
        """The delta, or None if T1 or T2 is missing or hidden."""
        if not (self.trace_marker_visible(1) and self.trace_marker_visible(2)):
            return None
        return self.trace_marker_delta()

    def trace_tag(self, n):
        return f"T{n}" + (" peak" if self._tmarkers[n]["mode"] == "peak" else "")

    def trace_value_text(self, n):
        """Readout block for cursor n: 'on <curve>' (if several), X and Y."""
        m = self._tmarkers[n]
        xv, yv = m["xy"]
        on = f"on {self._curve_names[m['trace']]}\n" if len(self._curve_names) > 1 else ""
        return f"{on}X = {self.fmt('x', xv)}\nY = {self.fmt('y', yv)}"

    def _update_readout(self, n):
        m = self._tmarkers[n]
        y = self._frame[m["trace"]] if m["trace"] < len(self._frame) else None
        if m["mode"] == "peak" and y is not None and len(y):
            idx = int(np.argmax(y))
            m["x"] = float(self._t[min(idx, self._size - 1)])
        else:
            idx = self.sample_at(m["x"])
        xv = float(self._t[idx])
        yv = float(y[idx]) if y is not None and idx < len(y) else None
        m["xy"] = (xv, yv)

    def _update_readouts(self):
        for n in self._tmarkers:
            self._update_readout(n)

    # ------------------------------------------------------------ readouts
    def readout(self, kind, n):
        """Readout text for marker ('m', n) or trace marker ('t', n)."""
        if kind == "m" and n in self._markers:
            axis = "Y" if self._markers[n]["orient"] == "h" else "X"
            return f"{axis} = {self.marker_value_text(n)}"
        if kind == "t" and n in self._tmarkers:
            return self.trace_value_text(n)
        return None

    # ------------------------------------------------------------ status
    def set_status(self, text):
        with self._lock:
            if text == self._status:
                return
            self._status = str(text)
        self._emit("status", self._status)

    def status(self):
        return self._status

    # ------------------------------------------------------------ settings
    def set_setting(self, key, value):
        """A block setting that front ends display (e.g. 'trace_mode')."""
        with self._lock:
            if self._settings.get(key) == value:
                return
            self._settings[key] = value
        self._emit("setting", key)

    def setting(self, key, default=None):
        return self._settings.get(key, default)

    def settings(self):
        return dict(self._settings)

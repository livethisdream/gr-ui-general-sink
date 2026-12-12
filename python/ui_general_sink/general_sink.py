#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
QT GUI General Sink

The GNU Radio side of gr-ui-general-sink: it turns input into frames of
curves and puts them in a ViewModel (view_model.py), which owns the display
state (axes, labels, markers, cursors, readouts, status). Front ends draw the
ViewModel: today the Qt widget GeneralPlot (plot_widget.py).

Input modes
  stream : scalar samples; the plot shows the last `size` samples (scrolling)
           or, with a trigger, frames of `size` samples cut at trigger points.
  vector : each input item is a vector of length `size` (FFT output, range
           profile, beam scan...); the plot shows the latest vector.

Processing (processing.py) sits between input and plot:
  transform  : none | mag | mag_db | pow_db
  trace_mode : clear | average | max_hold | min_hold   (avg_count frames)

Trigger (trigger.py)
  trigger_mode : free (no trigger) | auto (trigger, or update anyway after
                 a timeout) | normal (update only on a trigger)
  level / slope on one input (complex: |x|). Stream mode cuts frames with
  `trigger_pre` (0..1) of the frame before the trigger point; vector mode
  keeps the vectors that cross the level.
  Run state: run | single (capture one frame, then stop) | stop (freeze).

Point n is plotted at x = x_start + n * x_step in both modes.
"""

import threading
import time

import numpy as np
from gnuradio import gr

from .view_model import ViewModel
from .processing import TraceProcessor
from .trigger import (StreamTrigger, vector_trigger_mask, TRIGGER_MODES,
                      SLOPES)

MODES = ("stream", "vector")
DISPLAYS = ("qt", "web", "both")
RUN_STATES = ("run", "single", "stop")
AUTO_TIMEOUT = 0.5      # seconds without a trigger before 'auto' updates anyway
TRIGGER_MARKER = 0      # marker number used for the trigger level line

_TRACE_LABELS = [("Clear/write", "clear"), ("Average", "average"),
                 ("Max hold", "max_hold"), ("Min hold", "min_hold")]
_TRIG_LABELS = [("Free run", "free"), ("Auto", "auto"), ("Normal", "normal")]


class general_sink(gr.sync_block):
    def __init__(self, itype="float", size=1024, x_start=0.0, x_step=1.0,
                 name="", xlabel="Time", xunits="s", ylabel="Amplitude",
                 yunits="", ymin=-1.0, ymax=1.0, autoscale=False,
                 update_time=0.10, grid=True, nconnections=1, samp_rate=None,
                 markers=(), trace_markers=(), mode="stream",
                 transform="none", trace_mode="clear", avg_count=10,
                 trigger_mode="free", trigger_slope="rising",
                 trigger_level=0.0, trigger_channel=0, trigger_pre=0.25,
                 run_controls=True, panel=True, panel_collapsed=False,
                 theme="auto", display="qt", web_port=8090,
                 web_host="127.0.0.1"):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
        if display not in DISPLAYS:
            raise ValueError(f"display must be one of {DISPLAYS}, not {display!r}")
        if trigger_mode not in TRIGGER_MODES:
            raise ValueError(f"trigger_mode must be one of {TRIGGER_MODES}")
        if trigger_slope not in SLOPES:
            raise ValueError(f"trigger_slope must be one of {SLOPES}")
        # samp_rate is a convenience for time plots: x_step = 1/samp_rate
        if samp_rate:
            x_step = 1.0 / float(samp_rate)
        self._mode = mode
        self._complex = (itype == "complex")
        dtype = np.complex64 if self._complex else np.float32
        nconnections = max(1, int(nconnections))
        self._size = int(size)
        sig = (dtype, self._size) if mode == "vector" else dtype
        gr.sync_block.__init__(self, name="General Sink",
                               in_sig=[sig] * nconnections, out_sig=None)

        # ---- shared state: scheduler thread writes, GUI thread reads ----
        self._lock = threading.Lock()
        self._buf = np.zeros((nconnections, self._size), dtype=dtype)
        self._raw_new = False         # _buf changed since the last display update
        self._fresh = False           # processor has a new output to draw
        self._proc = TraceProcessor(transform, trace_mode, avg_count)
        self._trig_mode = trigger_mode
        self._trig = StreamTrigger(self._size, nconnections, dtype,
                                   trigger_level, trigger_slope, trigger_pre,
                                   trigger_channel)
        self._run = "run"
        self._last_trig = None        # monotonic time of the last trigger
        self._triggers = 0            # trigger count since run/single

        # ---- display state, shared by every front end ----
        names = self._proc.curve_names(nconnections, self._complex)
        self.model = ViewModel(
            curve_names=names, size=self._size, x_start=x_start, x_step=x_step,
            name=name, xlabel=xlabel, xunits=xunits, ylabel=ylabel,
            yunits=yunits, ymin=ymin, ymax=ymax, autoscale=autoscale,
            update_time=update_time, markers=markers,
            trace_markers=trace_markers)

        # ---- web front end: published when the flowgraph starts ----
        self._display = display
        self._web = (web_host, int(web_port)) if display in ("web", "both") else None
        self._web_server = None
        self._web_id = None
        # what a browser may do (the server validates the arguments)
        self._web_commands = {
            "trace_mode": self.set_trace_mode, "reset_trace": self.reset_trace,
            "avg_count": self.set_avg_count, "trigger_mode": self.set_trigger_mode,
            "trigger_level": self.set_trigger_level,
        }
        if run_controls:
            self._web_commands.update(run=self.run, single=self.single,
                                      stop=self.stop_display)
        self._theme = theme
        self._ticker = None
        self._ticker_stop = threading.Event()

        # ---- Qt front end (built in the GUI thread: top_block __init__) ----
        self.view = None
        self.widget = None
        self._select_trace = self._select_trig = lambda _v: None
        if display in ("qt", "both"):
            from .plot_widget import GeneralPlot      # Qt is only loaded here
            self.view = GeneralPlot(
                model=self.model, grid=grid, source=self._pull, panel=panel,
                panel_collapsed=panel_collapsed, theme=theme)
            self.widget = self.view   # what GRC places in the layout
            self._select_trace = self.view.add_menu_choice(
                "Trace mode", _TRACE_LABELS, trace_mode, self.set_trace_mode)
            self.view.add_menu_action("Reset trace", self.reset_trace)
            self._select_trig = self.view.add_menu_choice(
                "Trigger", _TRIG_LABELS, trigger_mode, self.set_trigger_mode)
            if run_controls:
                self.view.add_button("Run", self.run, "Continuous update")
                self.view.add_button("Single", self.single,
                                     "Capture one frame (next trigger), then stop")
                self.view.add_button("Stop", self.stop_display, "Freeze the display")
        self._trig_line = None
        self._sync_trigger_marker()
        self._publish_settings()
        self._update_status()

    # ------------------------------------------------------------ input
    def work(self, input_items, output_items):
        n = len(input_items[0])
        with self._lock:
            if self._run == "stop":
                return n                   # frozen: drop input
            if self._mode == "vector":
                self._work_vector(input_items)
            else:
                self._work_stream(input_items, n)
        return n

    def _work_vector(self, input_items):
        frames = np.stack(input_items)            # (ninputs, k, size)
        for i, x in enumerate(input_items):
            self._buf[i] = x[-1]                  # latest raw vector
        self._raw_new = True
        if self._trig_mode != "free":
            mask = vector_trigger_mask(frames[self._trig.channel],
                                       self._trig.level, self._trig.slope)
            if not mask.any():
                return
            frames = frames[:, mask]
            self._note_trigger(frames.shape[1])
        if self._run == "single":
            frames = frames[:, :1]
            self._run = "stop"
        self._proc.update(self._proc.to_linear(frames))
        self._fresh = True

    def _work_stream(self, input_items, n):
        s = self._size
        if n >= s:
            for i, x in enumerate(input_items):
                self._buf[i] = x[-s:]
        else:
            self._buf[:, :-n] = self._buf[:, n:]   # scroll left
            for i, x in enumerate(input_items):
                self._buf[i, -n:] = x
        self._raw_new = True
        if self._trig_mode == "free":
            return                                 # processed at display time
        frames = self._trig.feed(np.stack(input_items))
        if not frames:
            return
        self._note_trigger(len(frames))
        if self._run == "single":
            frames = frames[:1]
            self._run = "stop"
        self._proc.update(self._proc.to_linear(np.stack(frames, axis=1)))
        self._fresh = True

    def _note_trigger(self, count):
        self._last_trig = time.monotonic()
        self._triggers += count

    # ------------------------------------------------------------ display
    def _pull(self):
        """Called by the widget's timer: a new frame of curves, or None."""
        with self._lock:
            untriggered = self._needs_untriggered_update()
            if untriggered and self._raw_new:
                # free run (stream: the visible window), or 'auto' timeout
                self._proc.update(self._proc.to_linear(self._buf[:, None, :]))
                self._raw_new = False
                self._fresh = True
                if self._run == "single":
                    self._run = "stop"
            out = None
            if self._fresh:
                self._fresh = False
                out = self._proc.output()
            self._auto_waiting = untriggered and self._trig_mode == "auto"
        self._update_status()
        return None if out is None else list(out)

    def _needs_untriggered_update(self):
        if self._run == "stop":
            return False
        if self._trig_mode == "free":
            return self._mode == "stream"          # vector free run is per-vector
        if self._trig_mode == "auto" and self._run == "run":
            return (self._last_trig is None
                    or time.monotonic() - self._last_trig > AUTO_TIMEOUT)
        return False

    def _update_status(self):
        run, tm = self._run, self._trig_mode
        if run == "stop":
            text = "STOPPED"
        elif run == "single":
            text = "SINGLE: armed" if tm != "free" else "SINGLE"
        elif tm == "free":
            text = "RUN"
        elif tm == "auto" and getattr(self, "_auto_waiting", False):
            text = "AUTO (untriggered)"
        else:
            text = f"TRIG'D ({self._triggers})" if self._triggers else "ARMED"
        self.model.set_status(text)

    # ------------------------------------------------------------ lifecycle
    def start(self):
        """GNU Radio calls this when the flowgraph starts: publish the web
        display and, without a Qt window, start the display clock."""
        if self._web is not None and self._web_server is None:
            from .web_server import WebServer         # aiohttp only loaded here
            self._web_server = WebServer.get(*self._web)
            self._web_id = self._web_server.register(
                self.model, self.model.name, self._web_commands, self._theme)
            print(f"General Sink {self.model.name or self._web_id!r}: "
                  f"{self._web_server.url(self._web_id)}", flush=True)
        if self.view is None and self._ticker is None:
            self._ticker_stop.clear()
            self._ticker = threading.Thread(target=self._tick_loop,
                                            name="general-sink-tick", daemon=True)
            self._ticker.start()
        return True

    def stop(self):
        """GNU Radio calls this when the flowgraph stops."""
        if self._ticker is not None:
            self._ticker_stop.set()
            self._ticker.join(2)
            self._ticker = None
        if self._web_server is not None:
            self._web_server.unregister(self._web_id)
            self._web_server, self._web_id = None, None
        return True

    def _tick_loop(self):
        """Display clock for web-only sinks (the Qt timer does this otherwise)."""
        while not self._ticker_stop.wait(self.model.update_time()):
            frame = self._pull()
            if frame is not None:
                self.model.set_frame(frame)

    def web_url(self):
        """URL of this sink's web display while the flowgraph runs, else None."""
        if self._web_server is None:
            return None
        return self._web_server.url(self._web_id)

    def display(self):
        return self._display

    # ------------------------------------------------------------ run control
    def run(self):
        """Continuous update."""
        with self._lock:
            self._run = "run"
            self._trig.reset()
            self._triggers = 0
            self._last_trig = None
        self._update_status()

    def single(self):
        """Capture one frame (the next trigger, or the next frame in free
        run), then stop."""
        with self._lock:
            self._run = "single"
            self._trig.reset()
            self._triggers = 0
            self._raw_new = False
        self._update_status()

    def stop_display(self):
        """Freeze the display; input is dropped until run() or single().
        (The Stop button. Not to be confused with stop(), which GNU Radio
        calls when the flowgraph shuts down.)"""
        with self._lock:
            self._run = "stop"
        self._update_status()

    def run_state(self):
        return self._run

    def set_run_state(self, state):
        """'run' | 'single' | 'stop' (for GRC callbacks)."""
        {"run": self.run, "single": self.single, "stop": self.stop_display}[str(state)]()

    # ------------------------------------------------------------ trigger
    def set_trigger(self, mode=None, slope=None, level=None, channel=None, pre=None):
        """Change any trigger setting; None leaves it unchanged."""
        with self._lock:
            if mode is not None:
                if mode not in TRIGGER_MODES:
                    raise ValueError(f"trigger mode must be one of {TRIGGER_MODES}")
                self._trig_mode = mode
            self._trig.configure(level, slope, pre, channel)
            self._triggers = 0
            self._last_trig = None
        if mode is not None and self.view is not None:
            self.view.call_in_gui(lambda m=mode: self._select_trig(m))
        self._sync_trigger_marker()
        self._publish_settings()
        self._update_status()

    def set_trigger_mode(self, mode):
        self.set_trigger(mode=mode)

    def set_trigger_level(self, level):
        self.set_trigger(level=level)

    def set_trigger_slope(self, slope):
        self.set_trigger(slope=slope)

    def set_trigger_channel(self, channel):
        self.set_trigger(channel=channel)

    def set_trigger_pre(self, pre):
        self.set_trigger(pre=pre)

    def trigger(self):
        """(mode, slope, level, channel, pre)"""
        t = self._trig
        return (self._trig_mode, t.slope, t.level, t.channel, t.pre)

    def trigger_count(self):
        return self._triggers

    def _sync_trigger_marker(self):
        """Show the trigger level as a draggable line when it is meaningful
        (trigger on, and Y is in input units)."""
        show = self._trig_mode != "free" and self._proc.transform in ("none", "mag")
        if not show:
            self.model.remove_marker(TRIGGER_MARKER)
            return
        arrow = "↑" if self._trig.slope == "rising" else "↓"
        self.model.set_marker(TRIGGER_MARKER, "h", self._trig.level, "Trig " + arrow)

        if self.view is None:
            return

        def hook():                       # dragging the line moves the level
            line = self.view.marker_line(TRIGGER_MARKER)
            if line is not None and line is not self._trig_line:
                self._trig_line = line
                line.sigPositionChangeFinished.connect(
                    lambda l: self.set_trigger_level(l.value()))
        self.view.call_in_gui(hook)

    # ------------------------------------------------------------ processing
    def set_trace_mode(self, trace_mode):
        """'clear' | 'average' | 'max_hold' | 'min_hold' (resets the trace)."""
        with self._lock:
            self._proc.set_trace_mode(trace_mode)
            self._raw_new = True
        if self.view is not None:
            self.view.call_in_gui(lambda m=str(trace_mode): self._select_trace(m))
        self._publish_settings()

    def trace_mode(self):
        return self._proc.trace_mode()

    def set_avg_count(self, n):
        """Number of frames for 'average' mode."""
        with self._lock:
            self._proc.set_avg_count(n)
        self._publish_settings()

    def avg_count(self):
        return self._proc.avg_count()

    def reset_trace(self):
        """Restart averaging / holds from the next frame."""
        with self._lock:
            self._proc.reset()
            self._raw_new = True

    def transform(self):
        return self._proc.transform

    def _publish_settings(self):
        """Mirror block settings into the ViewModel so every front end
        (e.g. the browser's dropdowns) shows them."""
        t = self._trig
        for key, value in (("mode", self._mode), ("transform", self._proc.transform),
                           ("trace_mode", self._proc.trace_mode()),
                           ("avg_count", self._proc.avg_count()),
                           ("trigger_mode", self._trig_mode), ("trigger_slope", t.slope),
                           ("trigger_level", t.level)):
            self.model.set_setting(key, value)

    def mode(self):
        return self._mode


# The display API is exposed on the block so GRC callbacks and scripts can
# call it directly (sink.set_xlabel(...), sink.trace_marker(1), ...).
# Display state goes to the ViewModel; Qt-only settings go to the widget.
_MODEL_API = (
    "set_xlabel", "set_ylabel", "xlabel", "ylabel", "set_y_axis",
    "set_update_time", "set_x_axis", "set_x_start", "set_x_step", "x_axis",
    "set_samp_rate", "curve_names",
    "set_marker", "remove_marker", "clear_markers", "marker",
    "set_trace_marker", "remove_trace_marker", "clear_trace_markers",
    "trace_marker", "trace_marker_delta",
    "set_marker_visible", "set_trace_marker_visible", "marker_visible",
    "trace_marker_visible", "readout",
)
_VIEW_API = ("set_panel_collapsed", "panel_collapsed", "set_values_on_plot", "theme")


def _forward(target, name, doc_from):
    def method(self, *args, **kwargs):
        obj = getattr(self, target)
        if obj is None:                    # no Qt window (Display = Web)
            return None
        return getattr(obj, name)(*args, **kwargs)
    method.__name__ = name
    method.__doc__ = getattr(doc_from, name, None).__doc__ if doc_from else None
    return method


for _name in _MODEL_API:
    setattr(general_sink, _name, _forward("model", _name, ViewModel))
for _name in _VIEW_API:
    setattr(general_sink, _name, _forward("view", _name, None))

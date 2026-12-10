#!/usr/bin/env python3
"""
QT GUI General Sink

The GNU Radio side of gr-ui-general-sink: it turns input into frames of
curves and hands them to a GeneralPlot widget (plot_widget.py), which owns
the axes, labels and markers.

Input modes
  stream : scalar samples; the plot scrolls through the last `size` samples
           (like QT GUI Time Sink).
  vector : each input item is a vector of length `size` (FFT output, range
           profile, beam scan...); the plot shows the latest vector.

Processing (processing.py) sits between input and plot:
  transform  : none | mag | mag_db | pow_db
  trace_mode : clear | average | max_hold | min_hold   (avg_count frames)
In vector mode every input vector is processed; in stream mode the visible
window is processed at each display update.

Complex inputs with transform 'none' become two curves (Re, Im). Point n is
plotted at x = x_start + n * x_step in both modes.
"""

import threading

import numpy as np
from gnuradio import gr

from .plot_widget import GeneralPlot
from .processing import TraceProcessor, TRACE_MODES

_TRACE_LABELS = [("Clear/write", "clear"), ("Average", "average"),
                 ("Max hold", "max_hold"), ("Min hold", "min_hold")]

MODES = ("stream", "vector")


class general_sink(gr.sync_block):
    def __init__(self, itype="float", size=1024, x_start=0.0, x_step=1.0,
                 name="", xlabel="Time", xunits="s", ylabel="Amplitude",
                 yunits="", ymin=-1.0, ymax=1.0, autoscale=False,
                 update_time=0.10, grid=True, nconnections=1, samp_rate=None,
                 markers=(), trace_markers=(), mode="stream",
                 transform="none", trace_mode="clear", avg_count=10):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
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

        # shared state: scheduler thread writes, GUI thread reads
        self._lock = threading.Lock()
        self._buf = np.zeros((nconnections, self._size), dtype=dtype)
        self._fresh = False
        self._proc = TraceProcessor(transform, trace_mode, avg_count)
        names = self._proc.curve_names(nconnections, self._complex)

        # built in the GUI thread (top_block __init__)
        self.view = GeneralPlot(
            curve_names=names, size=self._size, x_start=x_start, x_step=x_step,
            name=name, xlabel=xlabel, xunits=xunits, ylabel=ylabel,
            yunits=yunits, ymin=ymin, ymax=ymax, autoscale=autoscale,
            update_time=update_time, grid=grid, markers=markers,
            trace_markers=trace_markers, source=self._pull)
        self.widget = self.view   # what GRC places in the layout

        self._select_trace = self.view.add_menu_choice(
            "Trace mode", _TRACE_LABELS, trace_mode, self.set_trace_mode)
        self.view.add_menu_action("Reset trace", self.reset_trace)

    # ------------------------------------------------------------ input
    def work(self, input_items, output_items):
        n = len(input_items[0])
        with self._lock:
            if self._mode == "vector":
                for i, x in enumerate(input_items):
                    self._buf[i] = x[-1]          # latest raw vector
                # every vector goes through processing (averaging, holds)
                self._proc.update(self._proc.to_linear(np.stack(input_items)))
            else:
                s = self._size
                if n >= s:
                    for i, x in enumerate(input_items):
                        self._buf[i] = x[-s:]
                else:
                    self._buf[:, :-n] = self._buf[:, n:]   # scroll left
                    for i, x in enumerate(input_items):
                        self._buf[i, -n:] = x
            self._fresh = True
        return n

    def _pull(self):
        """Called by the widget's timer: a new frame of curves, or None."""
        with self._lock:
            if not self._fresh:
                return None
            self._fresh = False
            if self._mode == "stream":
                # process the visible window once per display update
                self._proc.update(self._proc.to_linear(self._buf[:, None, :]))
            out = self._proc.output()
        return None if out is None else list(out)

    def mode(self):
        return self._mode

    # ------------------------------------------------------------ processing
    def set_trace_mode(self, trace_mode):
        """'clear' | 'average' | 'max_hold' | 'min_hold' (resets the trace)."""
        with self._lock:
            self._proc.set_trace_mode(trace_mode)
            self._fresh = True
        self.view.call_in_gui(lambda m=str(trace_mode): self._select_trace(m))

    def trace_mode(self):
        return self._proc.trace_mode()

    def set_avg_count(self, n):
        """Number of frames for 'average' mode."""
        with self._lock:
            self._proc.set_avg_count(n)

    def avg_count(self):
        return self._proc.avg_count()

    def reset_trace(self):
        """Restart averaging / holds from the next frame."""
        with self._lock:
            self._proc.reset()
            self._fresh = True

    def transform(self):
        return self._proc.transform


# The view API is exposed on the block so GRC callbacks and scripts can call
# it directly (sink.set_xlabel(...), sink.trace_marker(1), ...).
_FORWARD = (
    "set_xlabel", "set_ylabel", "xlabel", "ylabel", "set_y_axis",
    "set_update_time", "set_x_axis", "set_x_start", "set_x_step", "x_axis",
    "set_samp_rate", "curve_names",
    "set_marker", "remove_marker", "clear_markers", "marker",
    "set_trace_marker", "remove_trace_marker", "clear_trace_markers",
    "trace_marker", "trace_marker_delta",
)


def _forward(name):
    def method(self, *args, **kwargs):
        return getattr(self.view, name)(*args, **kwargs)
    method.__name__ = name
    method.__doc__ = getattr(GeneralPlot, name).__doc__
    return method


for _name in _FORWARD:
    setattr(general_sink, _name, _forward(_name))

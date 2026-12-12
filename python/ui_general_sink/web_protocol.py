#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Wire format between the General Sink web server and the browser.
Pure Python + numpy; see docs/web-display-design.md section 3.

Binary frame (server -> browser), little-endian:
    magic   4s   b"GSF1"
    seq     u32  frame counter
    flags   u16  bit 0: decimated (each point is a (min, max) pair)
    ncurves u16
    npoints u32  per curve, as sent (pairs count as 2 points)
    x_start f64  X of the first sent point
    x_step  f64  X step between sent points (pairs: between pairs)
    data    f32[ncurves * npoints], curve-major

JSON messages carry everything else (snapshot, state changes, readouts).
"""

import struct

import numpy as np

from .themes import THEME, curve_color, marker_color, trace_color

PROTOCOL = 1
MAGIC = b"GSF1"
HEADER = struct.Struct("<4sIHHIdd")
FLAG_DECIMATED = 1


# ------------------------------------------------------------ frames
def decimate(y, buckets):
    """Per-bucket (min, max) pairs, interleaved: [min0, max0, min1, max1, ...].
    Keeps peaks and spikes that plain subsampling would drop."""
    y = np.asarray(y, dtype=np.float32)
    n = len(y)
    per = int(np.ceil(n / buckets))
    pad = per * buckets - n
    if pad:
        y = np.concatenate([y, np.full(pad, y[-1], dtype=np.float32)])
    y = y.reshape(buckets, per)
    out = np.empty(buckets * 2, dtype=np.float32)
    out[0::2] = y.min(axis=1)
    out[1::2] = y.max(axis=1)
    return out, per


def encode_frame(seq, ys, x_start, x_step, width=None):
    """Pack curves into one binary frame. With a plot width (pixels), curves
    longer than 2x the width are decimated to min/max pairs per pixel."""
    ys = [np.asarray(y, dtype=np.float32) if y is not None else np.zeros(0, np.float32)
          for y in ys]
    n = max((len(y) for y in ys), default=0)
    flags = 0
    if width and n > 2 * int(width) > 0:
        buckets = int(width)
        packed = []
        per = 1
        for y in ys:
            if len(y) == 0:
                y = np.full(n, np.nan, np.float32)
            d, per = decimate(y, buckets)
            packed.append(d)
        ys = packed
        flags |= FLAG_DECIMATED
        x_step = x_step * per
        n = buckets * 2
    else:
        ys = [y if len(y) == n else np.concatenate([y, np.full(n - len(y), np.nan, np.float32)])
              for y in ys]
    head = HEADER.pack(MAGIC, seq & 0xFFFFFFFF, flags, len(ys), n,
                       float(x_start), float(x_step))
    body = b"".join(y.astype("<f4").tobytes() for y in ys)
    return head + body


def decode_frame(buf):
    """Inverse of encode_frame (used by tests and tools)."""
    magic, seq, flags, ncurves, n, x_start, x_step = HEADER.unpack_from(buf, 0)
    if magic != MAGIC:
        raise ValueError("not a General Sink frame")
    data = np.frombuffer(buf, dtype="<f4", offset=HEADER.size, count=ncurves * n)
    return {"seq": seq, "decimated": bool(flags & FLAG_DECIMATED),
            "x_start": x_start, "x_step": x_step,
            "curves": [data[i * n:(i + 1) * n] for i in range(ncurves)]}


# ------------------------------------------------------------ JSON state
def _rgb(c):
    return "rgb(%d,%d,%d)" % tuple(c[:3])


def theme_colors():
    """Both themes' colors as CSS strings, for the browser."""
    out = {}
    for name, th in THEME.items():
        out[name] = {
            "bg": _rgb(th["bg"]), "fg": _rgb(th["fg"]), "axis": _rgb(th["axis"]),
            "label_fill": "rgba(%d,%d,%d,%.2f)" % (*th["label_fill"][:3], th["label_fill"][3] / 255),
            "dot_edge": _rgb(th["dot_edge"]), "status": dict(th["status"]),
        }
    return out


def marker_json(model, n):
    st = model.marker_state(n)
    if st is None:
        return None
    return {"n": n, "orient": st["orient"], "value": st["value"],
            "visible": st["visible"], "tag": model.marker_tag(n),
            "title": model.marker_title(n), "readout": model.readout("m", n),
            "value_text": model.marker_value_text(n),
            "color": {t: _rgb(marker_color(t, n)) for t in THEME}}


def trace_marker_json(model, n):
    st = model.trace_marker_state(n)
    if st is None:
        return None
    x, y = st["xy"]
    return {"n": n, "mode": st["mode"], "x": st["x"], "trace": st["trace"],
            "visible": st["visible"], "xy": [x, y], "tag": model.trace_tag(n),
            "readout": model.readout("t", n),
            "x_text": model.fmt("x", x), "y_text": model.fmt("y", y),
            "color": {t: _rgb(trace_color(t, n)) for t in THEME}}


def labels_json(model):
    (xt, xu), (yt, yu) = model.xlabel(), model.ylabel()
    return {"x": {"text": xt, "units": xu}, "y": {"text": yt, "units": yu}}


def delta_json(model):
    d = model.visible_delta()
    if d is None:
        return None
    return {"dx": d[0], "dy": d[1], "dx_text": model.fmt("x", d[0]),
            "dy_text": model.fmt("y", d[1])}


def readouts_json(model):
    """Cursor readouts after a frame (they move with the data)."""
    return {"type": "readouts",
            "tmarkers": [trace_marker_json(model, n) for n in model.trace_markers()],
            "delta": delta_json(model)}


def snapshot(model, sink_id, controls=True, theme="auto", editable=True):
    """Everything a new browser needs to draw this sink ('hello' message)."""
    names = model.curve_names()
    x0, dx = model.x_axis()
    lo, hi = model.y_axis()
    return {
        "type": "hello", "protocol": PROTOCOL, "id": sink_id, "name": model.name,
        "curves": [{"name": nm, "color": {t: _rgb(curve_color(t, k)) for t in THEME}}
                   for k, nm in enumerate(names)],
        "size": model.size, "x_axis": {"start": x0, "step": dx},
        "x_range": list(model.x_range()),
        "labels": labels_json(model),
        "y_axis": {"min": lo, "max": hi, "autoscale": model.autoscale()},
        "markers": [marker_json(model, n) for n in model.markers()],
        "tmarkers": [trace_marker_json(model, n) for n in model.trace_markers()],
        "delta": delta_json(model),
        "status": model.status(), "update_time": model.update_time(),
        "controls": bool(controls), "editable": bool(editable),
        "settings": model.settings(),
        "theme": theme, "themes": theme_colors(),
    }


def event_json(model, event, data):
    """A ViewModel change event as a JSON 'state' message (None to skip)."""
    if event == "marker":
        return {"type": "marker", "n": data, "marker": marker_json(model, data)}
    if event == "tmarker":
        return {"type": "tmarker", "n": data, "tmarker": trace_marker_json(model, data),
                "delta": delta_json(model)}
    if event == "labels":
        return {"type": "labels", "labels": labels_json(model),
                "markers": [marker_json(model, n) for n in model.markers()],
                "tmarkers": [trace_marker_json(model, n) for n in model.trace_markers()],
                "delta": delta_json(model)}
    if event == "xaxis":
        x0, dx = model.x_axis()
        return {"type": "xaxis", "x_axis": {"start": x0, "step": dx},
                "x_range": list(model.x_range())}
    if event == "yrange":
        lo, hi = model.y_axis()
        return {"type": "yrange", "y_axis": {"min": lo, "max": hi,
                                             "autoscale": model.autoscale()}}
    if event == "status":
        return {"type": "status", "status": data}
    if event == "period":
        return {"type": "period", "update_time": data}
    if event == "setting":
        return {"type": "setting", "key": data, "value": model.setting(data)}
    return None

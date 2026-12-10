#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Trace processing for gr-ui-general-sink: what turns raw input into the curves
that get plotted. No Qt and no GNU Radio, so it is easy to test and reuse.

Y transform (fixed at construction; it decides how many curves there are)
  none    : real -> one curve; complex -> two curves (Re, Im)
  mag     : |x|
  mag_db  : 20*log10|x|   (for amplitudes, e.g. raw FFT output)
  pow_db  : 10*log10|x|   (for powers, e.g. |X|^2)

Trace mode (can change at runtime)
  clear    : show the latest frame ("clear/write")
  average  : running average of the first N frames, then exponential with
             alpha = 1/N (like a spectrum analyzer's trace average)
  max_hold : per-point maximum since the last reset
  min_hold : per-point minimum since the last reset

Averaging and holds happen in the linear domain (|x|^2 for mag_db, |x| for
pow_db) and the dB conversion comes last, so averaged noise is not biased
the way averaging in dB would be.
"""

import numpy as np

TRANSFORMS = ("none", "mag", "mag_db", "pow_db")
TRACE_MODES = ("clear", "average", "max_hold", "min_hold")
_TINY = 1e-30


class TraceProcessor:
    def __init__(self, transform="none", trace_mode="clear", avg_count=10):
        if transform not in TRANSFORMS:
            raise ValueError(f"transform must be one of {TRANSFORMS}, not {transform!r}")
        self.transform = transform
        self.reset()
        self._mode = "clear"
        self._avg = 10
        self.set_trace_mode(trace_mode)
        self.set_avg_count(avg_count)

    # ------------------------------------------------------------ settings
    def set_trace_mode(self, mode):
        mode = str(mode)
        if mode not in TRACE_MODES:
            raise ValueError(f"trace_mode must be one of {TRACE_MODES}, not {mode!r}")
        if mode != self._mode:
            self.reset()
        self._mode = mode

    def trace_mode(self):
        return self._mode

    def set_avg_count(self, n):
        self._avg = max(1, int(n))

    def avg_count(self):
        return self._avg

    def reset(self):
        self._acc = None
        self._count = 0

    # ------------------------------------------------------------ shapes
    def curve_names(self, ninputs, is_complex):
        names = []
        for i in range(ninputs):
            if is_complex and self.transform == "none":
                names += [f"Data {i} Re", f"Data {i} Im"]
            elif self.transform == "none":
                names.append(f"Data {i}")
            else:
                names.append(f"Data {i} " + {"mag": "|x|", "mag_db": "dB",
                                               "pow_db": "dB"}[self.transform])
        return names

    def to_linear(self, rows):
        """rows: (ninputs, k, N) raw frames -> (ncurves, k, N) float64, in the
        linear domain that averaging and holds work on."""
        rows = np.asarray(rows)
        if self.transform == "none":
            if np.iscomplexobj(rows):
                out = np.empty((rows.shape[0] * 2,) + rows.shape[1:])
                out[0::2] = rows.real
                out[1::2] = rows.imag
                return out
            return rows.astype(np.float64)
        mag = np.abs(rows).astype(np.float64)
        return mag * mag if self.transform == "mag_db" else mag

    # ------------------------------------------------------------ processing
    def update(self, lin):
        """Feed k frames: lin is (ncurves, k, N) from to_linear()."""
        k = lin.shape[1]
        if k == 0:
            return
        if self._mode == "clear":
            self._acc = lin[:, -1].copy()
            self._count += k
        elif self._mode == "max_hold":
            m = lin.max(axis=1)
            self._acc = m if self._acc is None else np.maximum(self._acc, m)
            self._count += k
        elif self._mode == "min_hold":
            m = lin.min(axis=1)
            self._acc = m if self._acc is None else np.minimum(self._acc, m)
            self._count += k
        else:  # average
            for j in range(k):
                self._count += 1
                a = max(1.0 / self._count, 1.0 / self._avg)
                f = lin[:, j]
                self._acc = f.copy() if self._acc is None else self._acc + a * (f - self._acc)

    def output(self):
        """Current curves (ncurves, N), or None before the first frame."""
        if self._acc is None:
            return None
        if self.transform in ("mag_db", "pow_db"):
            return 10.0 * np.log10(np.maximum(self._acc, _TINY))
        return self._acc.copy()

    def frames_seen(self):
        return self._count

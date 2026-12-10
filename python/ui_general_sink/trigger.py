#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Triggering for gr-ui-general-sink. Pure numpy: no Qt, no GNU Radio.

Stream mode: StreamTrigger finds level crossings in a continuous stream and
cuts out frames of `size` samples, with `pre` (0..1) of each frame before the
trigger point. A frame can span several work() calls. Frames never overlap
(the next search starts after the previous frame ends).

Vector mode: vector_trigger_mask() marks the vectors (frames) that contain a
crossing of the level: any point >= level (rising) or <= level (falling).

The trigger signal is the chosen input: its value for real input, |x| for
complex input.
"""

import numpy as np

TRIGGER_MODES = ("free", "auto", "normal")
SLOPES = ("rising", "falling")


def trigger_signal(x):
    return np.abs(x) if np.iscomplexobj(x) else x


def vector_trigger_mask(frames, level, slope="rising"):
    """frames: (k, N) vectors of the trigger input -> bool mask of length k."""
    s = trigger_signal(np.asarray(frames))
    if slope == "falling":
        return (s <= level).any(axis=-1)
    return (s >= level).any(axis=-1)


class StreamTrigger:
    MAX_FRAMES_PER_CALL = 64

    def __init__(self, size, ninputs, dtype, level=0.0, slope="rising",
                 pre=0.25, channel=0):
        self.size = int(size)
        self.ninputs = int(ninputs)
        self.dtype = dtype
        self.configure(level, slope, pre, channel)

    def configure(self, level=None, slope=None, pre=None, channel=None):
        if level is not None:
            self.level = float(level)
        if slope is not None:
            if slope not in SLOPES:
                raise ValueError(f"slope must be one of {SLOPES}, not {slope!r}")
            self.slope = slope
        if pre is not None:
            self.pre = min(max(float(pre), 0.0), 1.0)
        if channel is not None:
            self.channel = int(min(max(int(channel), 0), self.ninputs - 1))
        self.reset()

    def reset(self):
        self._hist = np.zeros((self.ninputs, 0), dtype=self.dtype)
        self._pending = None      # list of chunks of a frame still being filled
        self._need = 0            # samples still needed to finish it
        self._skip = 0            # first index in the next data[] that may trigger

    def _crossings(self, sig, start):
        """Indices p >= start where sig crosses the level between p-1 and p."""
        if start >= len(sig):
            return np.empty(0, dtype=int)
        a, b = sig[start - 1:-1], sig[start:]
        if self.slope == "rising":
            hit = (a < self.level) & (b >= self.level)
        else:
            hit = (a > self.level) & (b <= self.level)
        return start + np.nonzero(hit)[0]

    def feed(self, x):
        """x: (ninputs, n) new samples -> list of (ninputs, size) frames."""
        x = np.asarray(x, dtype=self.dtype)
        frames = []
        hist_len = self._hist.shape[1]
        data = np.concatenate([self._hist, x], axis=1)
        pos = max(self._skip, hist_len)

        if self._pending is not None:            # finish a frame in progress
            take = min(self._need, x.shape[1])
            self._pending.append(x[:, :take])
            self._need -= take
            if self._need == 0:
                frames.append(np.concatenate(self._pending, axis=1))
                self._pending = None
            pos = hist_len + take

        if self._pending is None:
            npre = int(round(self.pre * self.size))
            npost = self.size - npre
            sig = trigger_signal(data[self.channel])
            while len(frames) < self.MAX_FRAMES_PER_CALL:
                hits = self._crossings(sig, max(pos, npre, 1))
                if not len(hits):
                    break
                p = int(hits[0])
                if p + npost <= data.shape[1]:
                    frames.append(data[:, p - npre:p + npost].copy())
                    pos = p + npost
                else:                            # frame continues next call
                    self._pending = [data[:, p - npre:].copy()]
                    self._need = npost - (data.shape[1] - p)
                    pos = data.shape[1]
                    break

        # keep the last `size` samples as pre-trigger history
        keep = min(self.size, data.shape[1])
        self._hist = data[:, data.shape[1] - keep:].copy()
        self._skip = max(0, pos - (data.shape[1] - keep))
        return frames

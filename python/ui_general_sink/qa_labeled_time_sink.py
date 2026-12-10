#!/usr/bin/env python3
"""QA for labeled_time_sink. Runs headless (QT_QPA_PLATFORM=offscreen)."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from gnuradio import gr, gr_unittest, blocks
from PyQt5 import QtWidgets

try:
    from gnuradio.ui_general_sink import labeled_time_sink
except ImportError:  # running from the source tree
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui_general_sink import labeled_time_sink

_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


class qa_labeled_time_sink(gr_unittest.TestCase):

    def run_sink(self, itype, n=5000, size=1024):
        tb = gr.top_block()
        sink = labeled_time_sink(itype=itype, size=size, samp_rate=1e3,
                                 nconnections=2)
        mk = blocks.vector_source_c if itype == "complex" else blocks.vector_source_f
        data = np.arange(n) + (1j * np.arange(n) if itype == "complex" else 0)
        for i in range(2):
            tb.connect(mk(list(data)), (sink, i))
        tb.run()
        return sink, data

    def test_float_buffer_holds_latest(self):
        sink, data = self.run_sink("float")
        np.testing.assert_allclose(sink._buf[0], data[-1024:].real)
        np.testing.assert_allclose(sink._buf[1], data[-1024:].real)
        self.assertEqual(len(sink._curves), 2)

    def test_complex_curves(self):
        sink, data = self.run_sink("complex")
        np.testing.assert_allclose(sink._buf[0], data[-1024:])
        self.assertEqual(len(sink._curves), 4)  # Re/Im per input

    def test_short_stream_scrolls(self):
        sink, data = self.run_sink("float", n=100)
        np.testing.assert_allclose(sink._buf[0, -100:], data.real)
        np.testing.assert_allclose(sink._buf[0, :-100], 0)

    def test_labels_and_setters(self):
        sink = labeled_time_sink()
        self.assertEqual(sink.xlabel(), ("Time", "s"))
        sink.set_xlabel("Range", "m")
        sink.set_ylabel("Voltage", "V")
        _app.processEvents()  # setters are queued onto the GUI thread
        self.assertEqual(sink.xlabel(), ("Range", "m"))
        self.assertEqual(sink.ylabel(), ("Voltage", "V"))
        sink.set_samp_rate(2.0)
        self.assertAlmostEqual(sink._t[1], 0.5)
        self.assertEqual(sink.x_axis(), (0.0, 0.5))
        sink.set_y_axis(-5, 5)
        sink.set_update_time(0.05)
        _app.processEvents()

    def test_general_x_axis(self):
        # e.g. range bins: 0.5 m per bin starting at 10 m
        sink = labeled_time_sink(size=100, x_start=10.0, x_step=0.5,
                                 xlabel="Range", xunits="m")
        np.testing.assert_allclose(sink._t, 10.0 + 0.5 * np.arange(100))
        sink.set_x_axis(-50.0, 1.0)  # e.g. centered index
        _app.processEvents()
        self.assertEqual(sink.x_axis(), (-50.0, 1.0))
        self.assertAlmostEqual(sink._t[-1], 49.0)
        lo, hi = sink._plot.getViewBox().viewRange()[0]
        self.assertAlmostEqual(lo, -50.0)
        self.assertAlmostEqual(hi, 49.0)
        sink.set_x_step(-1.0)  # reversed axis still gives a valid range
        _app.processEvents()
        lo, hi = sink._plot.getViewBox().viewRange()[0]
        self.assertLess(lo, hi)

    def test_samp_rate_kwarg_sets_step(self):
        sink = labeled_time_sink(samp_rate=1e3)
        self.assertEqual(sink.x_axis(), (0.0, 1e-3))


if __name__ == "__main__":
    gr_unittest.run(qa_labeled_time_sink)

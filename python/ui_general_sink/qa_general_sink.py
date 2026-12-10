#!/usr/bin/env python3
"""QA for general_sink. Runs headless (QT_QPA_PLATFORM=offscreen)."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from gnuradio import gr, gr_unittest, blocks
from PyQt5 import QtWidgets

try:
    from gnuradio.ui_general_sink import general_sink
except ImportError:  # running from the source tree
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui_general_sink import general_sink

_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


class qa_general_sink(gr_unittest.TestCase):

    def run_sink(self, itype, n=5000, size=1024):
        tb = gr.top_block()
        sink = general_sink(itype=itype, size=size, samp_rate=1e3,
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
        sink = general_sink()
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
        sink = general_sink(size=100, x_start=10.0, x_step=0.5,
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
        sink = general_sink(samp_rate=1e3)
        self.assertEqual(sink.x_axis(), (0.0, 1e-3))

    def test_markers(self):
        sink = general_sink(yunits="V", xunits="s",
                            markers=[("h", 0.5, "Threshold"), ("v", 2e-3, "")])
        self.assertEqual(sink.marker(1), ("h", 0.5, "Threshold"))
        self.assertEqual(sink.marker(2), ("v", 2e-3, ""))
        self.assertIn("Threshold", sink._markers[1]["line"].label.format)
        self.assertEqual(sink._markers[1]["line"].angle, 0)
        self.assertEqual(sink._markers[2]["line"].angle, 90)
        # move, switch orientation, remove -- via thread-safe setters
        sink.set_marker(1, "h", -0.25, "Floor")
        sink.set_marker(2, "h", 0.1)
        _app.processEvents()
        self.assertEqual(sink.marker(1), ("h", -0.25, "Floor"))
        self.assertEqual(sink._markers[2]["line"].angle, 0)
        sink.remove_marker(2)
        _app.processEvents()
        self.assertIsNone(sink.marker(2))
        # units change updates the readout; braces in text are safe
        sink.set_marker(1, "h", 0.5, "{odd}")
        sink.set_ylabel("Power", "W")
        _app.processEvents()
        self.assertIn("W", sink._markers[1]["line"].label.textItem.toPlainText())
        self.assertIn("{odd}", sink._markers[1]["line"].label.textItem.toPlainText())
        # runtime add from the context menu + clear
        sink._add_marker_here("v")
        self.assertEqual(sink.marker(2)[0], "v")
        sink.clear_markers()
        _app.processEvents()
        self.assertEqual(sink._markers, {})

    def test_marker_off_ignored(self):
        sink = general_sink(markers=[("none", 1.0, ""), ("none", 0.0, "")])
        self.assertEqual(sink._markers, {})

    def test_trace_markers(self):
        size = 100
        sink = general_sink(size=size, x_start=0.0, x_step=0.1, yunits="V",
                            xunits="s", trace_markers=[("x", 2.04, 0), ("peak", 0, 0)])
        y = np.sin(np.linspace(0, np.pi, size)).astype(np.float32)  # peak mid-way
        sink.work([y], [])
        sink._refresh()
        x1, y1 = sink.trace_marker(1)
        self.assertAlmostEqual(x1, 2.0)              # snapped to nearest sample
        self.assertAlmostEqual(y1, y[20], places=6)
        x2, y2 = sink.trace_marker(2)
        self.assertAlmostEqual(y2, y.max(), places=6)
        self.assertAlmostEqual(x2, 0.1 * int(np.argmax(y)))
        dx, dy = sink.trace_marker_delta()
        self.assertAlmostEqual(dx, x2 - x1)
        self.assertAlmostEqual(dy, y2 - y1, places=6)
        self.assertTrue(sink._delta.isVisibleTo(sink.widget))
        self.assertIn("T1", sink._tmarkers[1]["line"].label.format)
        self.assertFalse(sink._tmarkers[2]["line"].movable)   # peak not draggable
        # move T1 via setter; dragging snaps to a sample
        sink.set_trace_marker(1, "x", 5.0, 0)
        _app.processEvents()
        self.assertAlmostEqual(sink.trace_marker(1)[0], 5.0)
        sink._tmarkers[1]["line"].setValue(3.33)
        sink._snap_tmarker(1)
        self.assertAlmostEqual(sink.trace_marker(1)[0], 3.3)
        # remove one -> delta hidden; clear all
        sink.remove_trace_marker(2)
        _app.processEvents()
        self.assertIsNone(sink.trace_marker_delta())
        self.assertFalse(sink._delta.isVisibleTo(sink.widget))
        sink._add_tmarker_here("peak")
        self.assertEqual(sink._tmarkers[2]["mode"], "peak")
        sink.clear_trace_markers()
        _app.processEvents()
        self.assertEqual(sink._tmarkers, {})

    def test_trace_marker_complex_trace_index(self):
        sink = general_sink(itype="complex", size=10,
                            trace_markers=[("x", 3, 1)])   # curve 1 = Im of input 0
        x = (np.arange(10) + 1j * 10 * np.arange(10)).astype(np.complex64)
        sink.work([x], [])
        sink._refresh()
        self.assertAlmostEqual(sink.trace_marker(1)[1], 30.0)

    def test_trace_marker_before_data(self):
        sink = general_sink(trace_markers=[("peak", 0, 0)])
        self.assertIsNone(sink.trace_marker(1)[1])
        self.assertIsNone(sink.trace_marker_delta())


if __name__ == "__main__":
    gr_unittest.run(qa_general_sink)

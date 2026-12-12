#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""QA for general_sink. Runs headless (QT_QPA_PLATFORM=offscreen)."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from gnuradio import gr, gr_unittest, blocks
from PyQt5 import QtGui, QtWidgets

try:
    from gnuradio.ui_general_sink import general_sink, GeneralPlot, TraceProcessor, ViewModel
    from gnuradio.ui_general_sink.trigger import StreamTrigger, vector_trigger_mask
except ImportError:  # running from the source tree
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from ui_general_sink import general_sink, GeneralPlot, TraceProcessor, ViewModel
    from ui_general_sink.trigger import StreamTrigger, vector_trigger_mask

_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

# Qt widgets must not be destroyed by Python's cycle collector in the middle
# of Qt event handling (that can crash inside pyqtgraph). Collect only between
# tests, at a safe point, and let Qt finish any deferred deletes.
import gc
import unittest
gc.disable()
_orig_cleanups = unittest.TestCase.doCleanups


def _cleanups_then_collect(self):
    result = _orig_cleanups(self)
    gc.collect()
    _app.processEvents()
    return result


unittest.TestCase.doCleanups = _cleanups_then_collect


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
        self.assertEqual(len(sink.view._curves), 2)

    def test_complex_curves(self):
        sink, data = self.run_sink("complex")
        np.testing.assert_allclose(sink._buf[0], data[-1024:])
        self.assertEqual(len(sink.view._curves), 4)  # Re/Im per input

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
        self.assertAlmostEqual(sink.view._t[1], 0.5)
        self.assertEqual(sink.x_axis(), (0.0, 0.5))
        sink.set_y_axis(-5, 5)
        sink.set_update_time(0.05)
        _app.processEvents()

    def test_general_x_axis(self):
        # e.g. range bins: 0.5 m per bin starting at 10 m
        sink = general_sink(size=100, x_start=10.0, x_step=0.5,
                                 xlabel="Range", xunits="m")
        np.testing.assert_allclose(sink.view._t, 10.0 + 0.5 * np.arange(100))
        sink.set_x_axis(-50.0, 1.0)  # e.g. centered index
        _app.processEvents()
        self.assertEqual(sink.x_axis(), (-50.0, 1.0))
        self.assertAlmostEqual(sink.view._t[-1], 49.0)
        lo, hi = sink.view._plot.getViewBox().viewRange()[0]
        self.assertAlmostEqual(lo, -50.0)
        self.assertAlmostEqual(hi, 49.0)
        sink.set_x_step(-1.0)  # reversed axis still gives a valid range
        _app.processEvents()
        lo, hi = sink.view._plot.getViewBox().viewRange()[0]
        self.assertLess(lo, hi)

    def test_samp_rate_kwarg_sets_step(self):
        sink = general_sink(samp_rate=1e3)
        self.assertEqual(sink.x_axis(), (0.0, 1e-3))

    def test_markers(self):
        sink = general_sink(yunits="V", xunits="s",
                            markers=[("h", 0.5, "Threshold"), ("v", 2e-3, "")])
        self.assertEqual(sink.marker(1), ("h", 0.5, "Threshold"))
        self.assertEqual(sink.marker(2), ("v", 2e-3, ""))
        self.assertIn("Threshold", sink.view._markers[1]["line"].label.format)
        self.assertEqual(sink.view._markers[1]["line"].angle, 0)
        self.assertEqual(sink.view._markers[2]["line"].angle, 90)
        # move, switch orientation, remove -- via thread-safe setters
        sink.set_marker(1, "h", -0.25, "Floor")
        sink.set_marker(2, "h", 0.1)
        _app.processEvents()
        self.assertEqual(sink.marker(1), ("h", -0.25, "Floor"))
        self.assertEqual(sink.view._markers[2]["line"].angle, 0)
        sink.remove_marker(2)
        _app.processEvents()
        self.assertIsNone(sink.marker(2))
        # units change updates the readout; braces in text are safe
        sink.set_marker(1, "h", 0.5, "{odd}")
        sink.set_ylabel("Power", "W")
        _app.processEvents()
        self.assertIn("W", sink.readout("m", 1))
        self.assertIn("{odd}", sink.view._markers[1]["line"].label.textItem.toPlainText())
        # runtime add from the context menu + clear
        sink.view._add_marker_here("v")
        self.assertEqual(sink.marker(2)[0], "v")
        sink.clear_markers()
        _app.processEvents()
        self.assertEqual(sink.view._markers, {})

    def test_marker_off_ignored(self):
        sink = general_sink(markers=[("none", 1.0, ""), ("none", 0.0, "")])
        self.assertEqual(sink.view._markers, {})

    def test_trace_markers(self):
        size = 100
        sink = general_sink(size=size, x_start=0.0, x_step=0.1, yunits="V",
                            xunits="s", trace_markers=[("x", 2.04, 0), ("peak", 0, 0)])
        y = np.sin(np.linspace(0, np.pi, size)).astype(np.float32)  # peak mid-way
        sink.work([y], [])
        sink.view._refresh()
        x1, y1 = sink.trace_marker(1)
        self.assertAlmostEqual(x1, 2.0)              # snapped to nearest sample
        self.assertAlmostEqual(y1, y[20], places=6)
        x2, y2 = sink.trace_marker(2)
        self.assertAlmostEqual(y2, y.max(), places=6)
        self.assertAlmostEqual(x2, 0.1 * int(np.argmax(y)))
        dx, dy = sink.trace_marker_delta()
        self.assertAlmostEqual(dx, x2 - x1)
        self.assertAlmostEqual(dy, y2 - y1, places=6)
        self.assertTrue(sink.view._delta.isVisibleTo(sink.widget))
        self.assertIn("T1", sink.view._tmarkers[1]["line"].label.format)
        self.assertFalse(sink.view._tmarkers[2]["line"].movable)   # peak not draggable
        # move T1 via setter; dragging snaps to a sample
        sink.set_trace_marker(1, "x", 5.0, 0)
        _app.processEvents()
        self.assertAlmostEqual(sink.trace_marker(1)[0], 5.0)
        sink.view._tmarkers[1]["line"].setValue(3.33)
        sink.view._snap_tmarker(1)
        self.assertAlmostEqual(sink.trace_marker(1)[0], 3.3)
        # remove one -> delta hidden; clear all
        sink.remove_trace_marker(2)
        _app.processEvents()
        self.assertIsNone(sink.trace_marker_delta())
        self.assertFalse(sink.view._delta.isVisibleTo(sink.widget))
        sink.view._add_tmarker_here("peak")
        self.assertEqual(sink.view._tmarkers[2]["mode"], "peak")
        sink.clear_trace_markers()
        _app.processEvents()
        self.assertEqual(sink.view._tmarkers, {})

    def test_trace_marker_complex_trace_index(self):
        sink = general_sink(itype="complex", size=10,
                            trace_markers=[("x", 3, 1)])   # curve 1 = Im of input 0
        x = (np.arange(10) + 1j * 10 * np.arange(10)).astype(np.complex64)
        sink.work([x], [])
        sink.view._refresh()
        self.assertAlmostEqual(sink.trace_marker(1)[1], 30.0)

    def test_trace_marker_before_data(self):
        sink = general_sink(trace_markers=[("peak", 0, 0)])
        self.assertIsNone(sink.trace_marker(1)[1])
        self.assertIsNone(sink.trace_marker_delta())

    # ---------------------------------------------------------- vector mode
    def test_vector_mode_shows_latest_vector(self):
        n = 64
        tb = gr.top_block()
        sink = general_sink(mode="vector", size=n, x_start=-32.0, x_step=1.0,
                            xlabel="Bin", xunits="", nconnections=2)
        frames = [np.full(n, k, dtype=np.float32) for k in range(5)]
        frames[-1] = np.arange(n, dtype=np.float32)
        src = blocks.vector_source_f(np.concatenate(frames).tolist(), vlen=n)
        src2 = blocks.vector_source_f(np.concatenate(frames).tolist(), vlen=n)
        tb.connect(src, (sink, 0))
        tb.connect(src2, (sink, 1))
        tb.run()
        np.testing.assert_allclose(sink._buf[0], np.arange(n))
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[0].xData, -32 + np.arange(n))
        np.testing.assert_allclose(sink.view._curves[0].yData, np.arange(n))
        self.assertEqual(sink.mode(), "vector")

    def test_vector_mode_complex_and_peak_marker(self):
        n = 128
        sink = general_sink(mode="vector", itype="complex", size=n,
                            x_start=-0.5, x_step=1.0 / n,
                            trace_markers=[("peak", 0, 0)])
        v = np.zeros(n, dtype=np.complex64)
        v[100] = 3 + 4j
        sink.work([np.stack([np.zeros(n, np.complex64), v])], [])
        sink.view._refresh()
        x, y = sink.trace_marker(1)
        self.assertAlmostEqual(y, 3.0)
        self.assertAlmostEqual(x, -0.5 + 100.0 / n)
        self.assertEqual(sink.curve_names(), ["Data 0 Re", "Data 0 Im"])

    def test_bad_mode_rejected(self):
        with self.assertRaises(ValueError):
            general_sink(mode="waterfall")

    def test_x_axis_change_replots_last_frame(self):
        sink = general_sink(size=10)
        sink.work([np.arange(10, dtype=np.float32)], [])
        sink.view._refresh()
        sink.set_x_axis(100.0, 2.0)
        _app.processEvents()
        np.testing.assert_allclose(sink.view._curves[0].xData, 100 + 2 * np.arange(10))

    def test_no_si_prefix_for_db(self):
        sink = general_sink(yunits="dB", markers=[("h", -0.005, "")])
        self.assertIn("-0.005 dB", sink.readout("m", 1))   # not "-5 mdB"
        self.assertFalse(sink.view._plot.getAxis("left").autoSIPrefix)
        sink.set_ylabel("Voltage", "V")
        _app.processEvents()
        self.assertTrue(sink.view._plot.getAxis("left").autoSIPrefix)

    # ------------------------------------------------- widget without GNU Radio
    def test_widget_standalone(self):
        frames = [[np.ones(8)]]
        w = GeneralPlot(size=8, source=lambda: frames.pop() if frames else None)
        w._refresh()
        np.testing.assert_allclose(w._curves[0].yData, np.ones(8))
        w._refresh()   # no new frame -> no error


class qa_side_panel(gr_unittest.TestCase):

    def test_readouts_live_in_panel_not_plot(self):
        sink = general_sink(yunits="V", markers=[("h", 0.5, "Thresh"), None],
                            trace_markers=[("x", 0.0, 0), ("x", 1.0, 0)])
        sink.work([np.linspace(0, 1, 1024).astype(np.float32)], [])
        sink.view._refresh()
        line_txt = sink.view._markers[1]["line"].label.textItem.toPlainText()
        self.assertEqual(line_txt, "Thresh")             # short tag on the plot
        self.assertIn("500 mV", sink.readout("m", 1))     # value in the panel
        self.assertIn("X =", sink.readout("t", 1))
        self.assertTrue(sink.view._delta_box.isVisibleTo(sink.view))
        sink.set_values_on_plot(True)
        _app.processEvents()
        self.assertIn("500 mV", sink.view._markers[1]["line"].label.textItem.toPlainText())

    def test_marker_toggle_hides_but_keeps(self):
        sink = general_sink(markers=[("h", 0.5, "")],
                            trace_markers=[("x", 0.0, 0), ("x", 0.001, 0)])
        sink.set_marker_visible(1, False)
        sink.set_trace_marker_visible(2, False)
        _app.processEvents()
        self.assertFalse(sink.view._markers[1]["line"].isVisibleTo(sink.view._plot.plotItem))
        self.assertFalse(sink.marker_visible(1))
        self.assertEqual(sink.marker(1)[1], 0.5)          # still there
        self.assertFalse(sink.view._rows[("m", 1)]["check"].isChecked())
        self.assertFalse(sink.view._delta_box.isVisibleTo(sink.view))  # T2 hidden
        # visibility survives a value change from a callback
        sink.set_marker(1, "h", 0.2)
        _app.processEvents()
        self.assertFalse(sink.view._markers[1]["line"].isVisibleTo(sink.view._plot.plotItem))
        # clicking the checkbox turns it back on
        sink.view._rows[("m", 1)]["check"].setChecked(True)
        self.assertTrue(sink.marker_visible(1))
        self.assertTrue(sink.view._markers[1]["line"].isVisibleTo(sink.view._plot.plotItem))

    def test_rows_follow_markers(self):
        sink = general_sink()
        self.assertTrue(sink.view._no_markers.isVisibleTo(sink.view))
        sink.set_marker(1, "v", 0.0, "Event")
        sink.set_trigger(mode="normal")
        _app.processEvents()
        order = [k for k in sorted(sink.view._rows, key=lambda k: (k[0] != "m", k[1]))]
        self.assertEqual(order, [("m", 0), ("m", 1)])     # trigger line first
        sink.clear_markers()
        _app.processEvents()
        self.assertEqual(sink.view._rows, {})

    def test_collapse_and_controls_in_panel(self):
        sink = general_sink()
        sink.view.resize(900, 400)
        sink.view.show()
        _app.processEvents()
        btns = [b.text() for b in sink.view._panel.findChildren(QtWidgets.QPushButton)]
        self.assertEqual(btns, ["Run", "Single", "Stop"])
        w_open = sink.view._plot.width()
        sink.set_panel_collapsed(True)
        _app.processEvents()
        self.assertTrue(sink.panel_collapsed())
        self.assertFalse(sink.view._panel.isVisible())
        self.assertGreater(sink.view._plot.width(), w_open + 100)
        sink.view._fold.click()                           # expand again
        _app.processEvents()
        self.assertFalse(sink.panel_collapsed())
        self.assertTrue(sink.view._panel.isVisible())
        sink.view.hide()

    def test_start_collapsed_and_no_panel(self):
        c = general_sink(panel_collapsed=True)
        self.assertTrue(c.panel_collapsed())
        bare = general_sink(panel=False, markers=[("h", 0.5, "")])
        self.assertFalse(bare.view._side.isVisibleTo(bare.view))
        self.assertIn("0.5", bare.view._markers[1]["line"].label.textItem.toPlainText())
        texts = [b.text() for b in bare.view.findChildren(QtWidgets.QPushButton)]
        self.assertEqual(texts, ["Run", "Single", "Stop"])   # bar under the plot


class qa_theme(gr_unittest.TestCase):

    def bg(self, sink):
        return sink.view._plot.backgroundBrush().color().getRgb()[:3]

    def test_auto_light_by_default(self):
        sink = general_sink(nconnections=2, markers=[("h", 0.5, "")])
        self.assertEqual(sink.theme(), "light")
        self.assertEqual(self.bg(sink), (255, 255, 255))
        # stock GNU Radio order: blue, red
        self.assertEqual(sink.view._curves[0].opts["pen"].color().getRgb()[:3], (0, 0, 255))
        self.assertEqual(sink.view._curves[1].opts["pen"].color().getRgb()[:3], (255, 0, 0))
        self.assertEqual(sink.view._plot.getAxis("left").textPen().color().getRgb()[:3], (0, 0, 0))

    def test_forced_dark(self):
        sink = general_sink(theme="dark", markers=[("h", 0.5, "")])
        self.assertEqual(sink.theme(), "dark")
        self.assertEqual(self.bg(sink), (0, 0, 0))
        self.assertIn("#141414", sink.view._panel.styleSheet())

    def test_auto_follows_dark_palette_on_show(self):
        sink = general_sink(markers=[("h", 0.5, "")], trace_markers=[("x", 0, 0)])
        pal = sink.view.palette()
        pal.setColor(QtGui.QPalette.Window, QtGui.QColor(30, 30, 30))
        sink.view.setPalette(pal)
        sink.view.show()
        _app.processEvents()
        self.assertEqual(sink.theme(), "dark")
        self.assertEqual(self.bg(sink), (0, 0, 0))
        mk = sink.view._markers[1]["line"].pen.color().getRgb()[:3]
        self.assertEqual(mk, (255, 200, 0))            # dark-theme marker color
        self.assertNotIn("#141414", sink.view._panel.styleSheet())  # native panel
        sink.view.hide()

    def test_bad_theme(self):
        with self.assertRaises(ValueError):
            general_sink(theme="blue")


class qa_view_model(gr_unittest.TestCase):
    """Display state without any GUI."""

    def test_events_and_state(self):
        m = ViewModel(size=10, x_start=0.0, x_step=0.1, yunits="V")
        events = []
        m.subscribe(lambda e, d: events.append((e, d)))
        m.set_marker(1, "h", 0.5, "Thresh")
        m.move_marker(1, 0.25)
        m.move_marker(1, 0.25)                 # no change -> no event
        m.set_marker_visible(1, False)
        m.set_ylabel("Power", "W")
        m.set_status("RUN")
        m.set_status("RUN")                    # no change -> no event
        self.assertEqual(events, [("marker", 1), ("marker", 1), ("marker", 1),
                                  ("labels", "y"), ("status", "RUN")])
        self.assertEqual(m.marker(1), ("h", 0.25, "Thresh"))
        self.assertFalse(m.marker_visible(1))
        self.assertEqual(m.readout("m", 1), "Y = 250 mW")

    def test_cursor_readouts_follow_frames(self):
        m = ViewModel(size=100, x_step=0.1, trace_markers=[("x", 2.04, 0), ("peak", 0, 0)])
        y = np.sin(np.linspace(0, np.pi, 100))
        m.set_frame([y])
        self.assertAlmostEqual(m.trace_marker(1)[0], 2.0)          # snapped read
        self.assertAlmostEqual(m.trace_marker(2)[1], y.max())
        m.move_trace_marker(1, 3.33)
        self.assertAlmostEqual(m.trace_marker_state(1)["x"], 3.33)  # mid-drag
        m.move_trace_marker(1, 3.33, snap=True)
        self.assertAlmostEqual(m.trace_marker_state(1)["x"], 3.3)
        m.set_trace_marker_visible(2, False)
        self.assertIsNone(m.visible_delta())
        self.assertIsNotNone(m.trace_marker_delta())
        m.set_x_axis(10.0, 1.0)                                    # readouts recompute
        self.assertAlmostEqual(m.trace_marker(2)[0], 10.0 + int(np.argmax(y)))

    def test_formatting(self):
        si_format = sys.modules[ViewModel.__module__].si_format
        self.assertEqual(si_format(0.0005, "V"), "500 \u00b5V")
        self.assertEqual(si_format(-200e3, "Hz"), "-200 kHz")
        self.assertEqual(si_format(0, "Hz"), "0 Hz")
        m = ViewModel(yunits="dB")
        self.assertEqual(m.fmt("y", -0.005), "-0.005 dB")
        self.assertEqual(m.fmt("y", None), "--")

    def test_package_import_does_not_load_qt(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, %r); import ui_general_sink as u; "
                "u.general_sink; u.ViewModel; "
                "print('PyQt5' in sys.modules, 'pyqtgraph' in sys.modules)"
                % os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, check=True).stdout.split()
        self.assertEqual(out, ["False", "False"])


class qa_shared_model(gr_unittest.TestCase):
    """Two front ends on one ViewModel stay in sync (stand-in for Qt + web)."""

    def test_two_views_sync(self):
        m = ViewModel(size=50, x_step=1.0, yunits="V")
        a, b = GeneralPlot(model=m), GeneralPlot(model=m)
        a.set_marker(1, "h", 0.5, "Thresh")            # via view A's API
        self.assertAlmostEqual(b.marker_line(1).value(), 0.5)
        a.marker_line(1).setValue(0.3)                 # drag in view A
        self.assertAlmostEqual(b.marker_line(1).value(), 0.3)
        self.assertIn("300 mV", b.readout("m", 1))
        b._rows[("m", 1)]["check"].setChecked(False)  # untick in view B
        self.assertFalse(a.marker_line(1).isVisibleTo(a._plot.plotItem))
        m.set_frame([np.arange(50.0)])
        np.testing.assert_allclose(a._curves[0].yData, b._curves[0].yData)
        m.set_ylabel("Current", "A")
        self.assertIn("A", b._plot.getAxis("left").labelString())
        b.set_values_on_plot(True)                     # per-view setting
        self.assertNotIn("300", a.marker_line(1).label.format)
        self.assertIn("300", b.marker_line(1).label.format)

    def test_changes_from_another_thread(self):
        import threading
        sink = general_sink(size=20)
        t = threading.Thread(target=lambda: (sink.set_marker(2, "v", 0.0, "Ev"),
                                             sink.set_ylabel("Voltage", "V")))
        t.start()
        t.join()
        self.assertEqual(sink.marker(2), ("v", 0.0, "Ev"))   # model updated at once
        _app.processEvents()                                  # view catches up
        self.assertIsNotNone(sink.view.marker_line(2))
        self.assertIn("Voltage", sink.view._plot.getAxis("left").labelString())


def _web_modules():
    """web_protocol / web_server modules, or None if aiohttp is missing."""
    pkg = sys.modules[ViewModel.__module__].__name__.rsplit(".", 1)[0]
    try:
        import importlib
        return (importlib.import_module(pkg + ".web_protocol"),
                importlib.import_module(pkg + ".web_server"))
    except ImportError:
        return None


class qa_web_protocol(gr_unittest.TestCase):

    def test_frame_roundtrip(self):
        wp, _ = _web_modules()
        ys = [np.arange(10, dtype=np.float32), -np.arange(10, dtype=np.float32)]
        f = wp.decode_frame(wp.encode_frame(7, ys, -1.0, 0.5))
        self.assertEqual((f["seq"], f["decimated"], f["x_start"], f["x_step"]), (7, False, -1.0, 0.5))
        np.testing.assert_allclose(f["curves"][1], ys[1])

    def test_decimation_keeps_peaks(self):
        wp, _ = _web_modules()
        y = np.zeros(4096, np.float32)
        y[1234] = 5.0                              # a one-sample spike
        f = wp.decode_frame(wp.encode_frame(1, [y], 0.0, 1.0, width=500))
        self.assertTrue(f["decimated"])
        self.assertEqual(len(f["curves"][0]), 1000)    # 500 (min, max) pairs
        self.assertEqual(f["curves"][0].max(), 5.0)
        self.assertAlmostEqual(f["x_step"], 9.0)       # ceil(4096 / 500) samples per pair
        g = wp.decode_frame(wp.encode_frame(1, [y], 0.0, 1.0, width=3000))
        self.assertFalse(g["decimated"])               # not worth it below 2x width

    def test_snapshot_and_events(self):
        wp, _ = _web_modules()
        m = ViewModel(size=8, yunits="V", markers=[("h", 0.5, "Thr")],
                      trace_markers=[("peak", 0, 0)])
        m.set_frame([np.arange(8.0)])
        hello = wp.snapshot(m, "s1")
        self.assertEqual(hello["markers"][0]["readout"], "Y = 500 mV")
        self.assertEqual(hello["tmarkers"][0]["xy"], [7.0, 7.0])
        self.assertIn("light", hello["themes"])
        ev = wp.event_json(m, "status", "RUN")
        self.assertEqual(ev, {"type": "status", "status": "RUN"})
        self.assertIsNone(wp.event_json(m, "frame", 1))


class qa_web_server(gr_unittest.TestCase):

    def setUp(self):
        mods = _web_modules()
        if mods is None:
            self.skipTest("aiohttp not installed")
        self.wp, self.ws = mods
        self.srv = self.ws.WebServer("127.0.0.1", 0)
        self.srv.start()

    def tearDown(self):
        self.srv.stop()

    def run_client(self, sink_id, script):
        import asyncio
        import aiohttp

        async def main():
            async with aiohttp.ClientSession() as http:
                async with http.ws_connect(f"http://127.0.0.1:{self.srv.port}/ws/{sink_id}") as ws:
                    return await script(ws)
        return asyncio.run(asyncio.wait_for(main(), 10))

    @staticmethod
    async def next_json(ws, typ):
        import json
        while True:
            msg = await ws.receive()
            if msg.type.name == "TEXT":
                d = json.loads(msg.data)
                if d["type"] == typ:
                    return d

    @staticmethod
    async def wait_json(ws, typ, pred):
        """Skip messages (e.g. echoes of our own edits) until one matches."""
        import json
        while True:
            msg = await ws.receive()
            if msg.type.name == "TEXT":
                d = json.loads(msg.data)
                if d["type"] == typ and pred(d):
                    return d

    @staticmethod
    async def next_frame(ws):
        while True:
            msg = await ws.receive()
            if msg.type.name == "BINARY":
                return msg.data

    def test_hello_frames_commands_and_state(self):
        import asyncio
        m = ViewModel(size=64, x_step=1.0, yunits="V", name="Scope")
        calls = []
        sid = self.srv.register(m, "Scope", {
            "run": lambda: calls.append("run"), "single": lambda: calls.append("single"),
            "stop": lambda: (calls.append("stop"), m.set_status("STOPPED"))})
        self.assertEqual(sid, "scope")
        self.assertEqual(self.srv.register(ViewModel(), "Scope"), "scope-2")   # unique ids

        async def script(ws):
            hello = await self.next_json(ws, "hello")
            self.assertEqual((hello["id"], hello["name"], hello["controls"]), ("scope", "Scope", True))
            m.set_frame([np.arange(64.0)])
            f = self.wp.decode_frame(await self.next_frame(ws))
            np.testing.assert_allclose(f["curves"][0], np.arange(64.0))
            await ws.send_str('{"cmd": "stop"}')
            self.assertEqual((await self.next_json(ws, "status"))["status"], "STOPPED")
            await asyncio.get_event_loop().run_in_executor(
                None, lambda: m.set_marker(1, "h", 0.25, "Thr"))
            mk = await self.next_json(ws, "marker")
            self.assertEqual(mk["marker"]["readout"], "Y = 250 mV")
            await ws.send_str('{"cmd": "view", "width": 10}')     # decimate to 10 px
            m.set_frame([np.arange(64.0)])
            g = self.wp.decode_frame(await self.next_frame(ws))
            while not g["decimated"]:
                g = self.wp.decode_frame(await self.next_frame(ws))
            self.assertEqual(len(g["curves"][0]), 20)
            await ws.send_str('{"cmd": "trace_mode", "value": "average"}')   # not offered: ignored
            return True
        self.assertTrue(self.run_client(sid, script))
        self.assertEqual(calls, ["stop"])

    def run_two(self, sink_id, script):
        """Two browsers on the same sink."""
        import asyncio
        import aiohttp

        async def main():
            async with aiohttp.ClientSession() as http:
                url = f"http://127.0.0.1:{self.srv.port}/ws/{sink_id}"
                async with http.ws_connect(url) as a, http.ws_connect(url) as b:
                    await self.next_json(a, "hello")
                    await self.next_json(b, "hello")
                    return await script(a, b)
        return asyncio.run(asyncio.wait_for(main(), 10))

    def test_edits_reach_every_viewer(self):
        import json
        m = ViewModel(size=100, x_step=0.1, yunits="V", trace_markers=[("x", 1.0, 0)])
        m.set_frame([np.arange(100.0)])
        sid = self.srv.register(m, "Edit")

        async def script(a, b):
            await a.send_str(json.dumps({"cmd": "add_marker", "orient": "h", "value": 0.5,
                                         "text": "Thr"}))
            mk = await self.next_json(b, "marker")             # B sees A's new marker
            self.assertEqual((mk["n"], mk["marker"]["readout"]), (1, "Y = 500 mV"))
            await b.send_str(json.dumps({"cmd": "move_marker", "n": 1, "value": 0.25}))
            await self.wait_json(a, "marker", lambda d: d["marker"]["value"] == 0.25)
            await a.send_str(json.dumps({"cmd": "set_marker_visible", "n": 1, "on": False}))
            await self.wait_json(b, "marker", lambda d: not d["marker"]["visible"])
            await b.send_str(json.dumps({"cmd": "move_trace_marker", "n": 1, "x": 3.33,
                                         "snap": True}))
            t = await self.wait_json(a, "tmarker", lambda d: d["n"] == 1)
            self.assertAlmostEqual(t["tmarker"]["x"], 3.3)       # snapped to a sample
            self.assertAlmostEqual(t["tmarker"]["xy"][1], 33.0)
            await a.send_str(json.dumps({"cmd": "set_ylabel", "text": "Current", "units": "A"}))
            lab = await self.wait_json(b, "labels", lambda d: True)
            self.assertEqual(lab["labels"]["y"], {"text": "Current", "units": "A"})
            await a.send_str(json.dumps({"cmd": "add_trace_marker", "mode": "peak", "x": 0,
                                         "trace": 0}))
            await self.wait_json(b, "tmarker", lambda d: d["n"] == 2)
            await b.send_str(json.dumps({"cmd": "remove_marker", "n": 1}))
            await self.wait_json(a, "marker", lambda d: d["marker"] is None)
            return True
        self.assertTrue(self.run_two(sid, script))
        self.assertIsNone(m.marker(1))
        self.assertEqual(m.ylabel(), ("Current", "A"))
        self.assertEqual(m.trace_markers(), [1, 2])

    def test_bad_commands_are_ignored(self):
        import json
        m = ViewModel(size=10, markers=[("h", 0.5, "keep")])
        sid = self.srv.register(m, "Bad")
        bad = [
            "not json", "[1, 2]", json.dumps({"cmd": "nope"}),
            json.dumps({"cmd": "move_marker", "n": 1, "value": "1e400"}),
            json.dumps({"cmd": "move_marker", "n": 1, "value": None}),
            json.dumps({"cmd": "move_marker", "n": 1, "value": True}),
            json.dumps({"cmd": "move_marker", "n": 500, "value": 1}),
            json.dumps({"cmd": "move_marker", "n": 1.5, "value": 1}),
            json.dumps({"cmd": "add_marker", "orient": "diag", "value": 1}),
            json.dumps({"cmd": "remove_marker", "n": 0}),        # trigger line can't be removed
            json.dumps({"cmd": "set_xlabel", "text": 42}),
            json.dumps({"cmd": "view", "width": -5}),
        ]
        huge = json.dumps({"cmd": "set_ylabel", "text": "x" * 5000, "units": "u" * 500})

        async def script(a, b):
            for msg in bad:
                await a.send_str(msg)
            await a.send_str(huge)                               # accepted, but truncated
            lab = await self.next_json(b, "labels")
            self.assertEqual((len(lab["labels"]["y"]["text"]), len(lab["labels"]["y"]["units"])),
                             (80, 20))
            return True
        self.assertTrue(self.run_two(sid, script))
        self.assertEqual(m.marker(1), ("h", 0.5, "keep"))         # untouched

    def test_trigger_line_drag_sets_level_and_settings_sync(self):
        import json
        levels, modes = [], []
        m = ViewModel(size=10)
        m.set_marker(0, "h", 0.5, "Trig")
        m.set_setting("trace_mode", "clear")
        sid = self.srv.register(m, "Trig", {
            "trigger_level": levels.append,
            "trace_mode": lambda v: (modes.append(v), m.set_setting("trace_mode", v))})

        async def script(a, b):
            await a.send_str(json.dumps({"cmd": "move_marker", "n": 0, "value": 0.7}))
            await self.wait_json(b, "marker", lambda d: d["marker"]["value"] == 0.7)
            await a.send_str(json.dumps({"cmd": "move_marker", "n": 0, "value": 0.8,
                                         "final": True}))
            await self.wait_json(b, "marker", lambda d: d["marker"]["value"] == 0.8)
            await a.send_str(json.dumps({"cmd": "trace_mode", "value": "max_hold"}))
            st = await self.wait_json(b, "setting", lambda d: True)
            self.assertEqual((st["key"], st["value"]), ("trace_mode", "max_hold"))
            await a.send_str(json.dumps({"cmd": "trace_mode", "value": "bogus"}))
            return True
        self.assertTrue(self.run_two(sid, script))
        self.assertEqual(levels, [0.8])                           # only the drag's end
        self.assertEqual(modes, ["max_hold"])

    def test_http_endpoints(self):
        import urllib.request, urllib.error, json
        self.srv.register(ViewModel(name="A"), "A")
        base = f"http://127.0.0.1:{self.srv.port}"
        sinks = json.load(urllib.request.urlopen(base + "/api/sinks"))
        self.assertEqual(sinks, [{"id": "a", "name": "A"}])
        page = urllib.request.urlopen(base + "/").read().decode()
        self.assertIn("uPlot.iife.min.js", page)
        self.assertEqual(urllib.request.urlopen(base + "/static/app.js").status, 200)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/ws/nope")

    def test_port_in_use_is_a_clear_error(self):
        other = self.ws.WebServer("127.0.0.1", self.srv.port)
        with self.assertRaises(RuntimeError) as cm:
            other.start()
        self.assertIn("could not listen", str(cm.exception))


class qa_web_block(gr_unittest.TestCase):

    def test_web_only_sink_lifecycle(self):
        if _web_modules() is None:
            self.skipTest("aiohttp not installed")
        import urllib.request, json, time
        sink = general_sink(size=32, name="Web Only", display="web", web_port=0,
                            update_time=0.02)
        self.assertIsNone(sink.view)
        self.assertIsNone(sink.widget)
        self.assertIsNone(sink.panel_collapsed())        # Qt-only API: no-op
        sink.set_marker(1, "h", 0.5)                      # display API still works
        self.assertEqual(sink.marker(1), ("h", 0.5, ""))
        self.assertTrue(sink.start())
        try:
            url = sink.web_url()
            self.assertTrue(url.endswith("/#web-only"))
            base = url.split("#")[0]
            self.assertEqual(json.load(urllib.request.urlopen(base + "api/sinks"))[0]["id"],
                             "web-only")
            sink.work([np.arange(32, dtype=np.float32)], [])
            for _ in range(100):                          # the ticker pulls frames
                if sink.model.frame()[0] > 0:
                    break
                time.sleep(0.02)
            np.testing.assert_allclose(sink.model.frame()[1][0], np.arange(32))
        finally:
            self.assertTrue(sink.stop())
        self.assertIsNone(sink.web_url())

    def test_web_edits_reach_qt_window_and_block(self):
        """Display = Both: a browser edit shows in the Qt window; browser
        trace/trigger changes reach the block and its settings."""
        if _web_modules() is None:
            self.skipTest("aiohttp not installed")
        import asyncio, json
        import aiohttp
        _wp, wsmod = _web_modules()
        sink = general_sink(size=32, name="Both", display="both", web_port=0,
                            trigger_mode="normal", trigger_level=0.3)
        sink.start()
        try:
            port = sink._web_server.port

            async def main():
                async with aiohttp.ClientSession() as http:
                    async with http.ws_connect(f"http://127.0.0.1:{port}/ws/both") as ws:
                        hello = await qa_web_server.next_json(ws, "hello")
                        self.assertEqual(hello["settings"]["trigger_mode"], "normal")
                        await ws.send_str(json.dumps({"cmd": "add_marker", "orient": "v",
                                                      "value": 0.0, "text": "Ev"}))
                        await ws.send_str(json.dumps({"cmd": "trace_mode", "value": "max_hold"}))
                        await ws.send_str(json.dumps({"cmd": "move_marker", "n": 0,
                                                      "value": 0.6, "final": True}))
                        await qa_web_server.next_json(ws, "setting")
                        for _ in range(50):
                            if abs(sink.trigger()[2] - 0.6) < 1e-9:
                                break
                            await asyncio.sleep(0.02)
            asyncio.run(asyncio.wait_for(main(), 10))
            _app.processEvents()
            self.assertEqual(sink.marker(1), ("v", 0.0, "Ev"))
            self.assertIsNotNone(sink.view.marker_line(1))       # drawn in the Qt window
            self.assertEqual(sink.trace_mode(), "max_hold")
            self.assertAlmostEqual(sink.trigger()[2], 0.6)       # trigger line drag
            self.assertEqual(sink.model.setting("trigger_level"), 0.6)
        finally:
            sink.stop()

    def test_flowgraph_shutdown_does_not_freeze_display(self):
        tb = gr.top_block()
        sink = general_sink(size=16)
        tb.connect(blocks.vector_source_f(list(np.arange(64.0)), False), sink)
        tb.run()                                          # source ends -> scheduler stop()
        self.assertEqual(sink.run_state(), "run")
        sink.stop_display()                               # the Stop button
        self.assertEqual(sink.run_state(), "stop")
        sink.set_run_state("run")
        self.assertEqual(sink.run_state(), "run")


class qa_trace_processor(gr_unittest.TestCase):
    """Processing math, no Qt or flowgraph involved."""

    def feed(self, p, frames):
        p.update(p.to_linear(np.asarray(frames)[None, :, :]))   # 1 input, k frames
        return p.output()[0]

    def test_transforms(self):
        x = np.array([[3 + 4j, 0.1 + 0j]])
        self.assertEqual(TraceProcessor("none").to_linear(x[:, None]).shape, (2, 1, 2))
        np.testing.assert_allclose(self.feed(TraceProcessor("mag"), x), [5, 0.1])
        np.testing.assert_allclose(self.feed(TraceProcessor("mag_db"), x),
                                   [20 * np.log10(5), -20])
        np.testing.assert_allclose(self.feed(TraceProcessor("pow_db"), [[100.0, 1e-3]]),
                                   [20, -30])
        self.assertEqual(TraceProcessor("mag_db").output(), None)
        self.assertTrue(np.isfinite(self.feed(TraceProcessor("pow_db"), [[0.0]])).all())

    def test_average_is_cumulative_then_exponential(self):
        p = TraceProcessor("none", "average", avg_count=4)
        out = self.feed(p, [[1.0], [2.0], [3.0], [4.0]])   # cumulative mean
        self.assertAlmostEqual(out[0], 2.5)
        out = self.feed(p, [[10.0]])                         # then alpha = 1/4
        self.assertAlmostEqual(out[0], 2.5 + 0.25 * (10 - 2.5))
        self.assertEqual(p.frames_seen(), 5)

    def test_average_in_linear_domain(self):
        # averaging |x|^2 then dB: mean power of 1 and 3 (V) is 5 -> 6.99 dB
        p = TraceProcessor("mag_db", "average", avg_count=2)
        self.assertAlmostEqual(self.feed(p, [[1.0], [3.0]])[0], 10 * np.log10(5), places=6)

    def test_holds_and_reset(self):
        p = TraceProcessor("none", "max_hold")
        np.testing.assert_allclose(self.feed(p, [[1, 5], [3, 2]]), [3, 5])
        np.testing.assert_allclose(self.feed(p, [[0, 9]]), [3, 9])
        p.set_trace_mode("min_hold")          # mode change resets
        np.testing.assert_allclose(self.feed(p, [[4, 4], [2, 6]]), [2, 4])
        p.reset()
        self.assertIsNone(p.output())
        with self.assertRaises(ValueError):
            p.set_trace_mode("peak")
        with self.assertRaises(ValueError):
            TraceProcessor("log")


class qa_general_sink_processing(gr_unittest.TestCase):

    def test_vector_mode_averages_every_vector(self):
        n = 16
        sink = general_sink(mode="vector", size=n, transform="pow_db",
                            trace_mode="average", avg_count=100)
        frames = np.array([np.full(n, v, np.float32) for v in (1.0, 3.0)])
        sink.work([frames], [])               # two vectors in one call
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[0].yData, 10 * np.log10(2.0), rtol=1e-6)
        self.assertEqual(sink.curve_names(), ["Data 0 dB"])

    def test_complex_magnitude_is_one_curve(self):
        sink = general_sink(itype="complex", mode="vector", size=4, transform="mag",
                            nconnections=2)
        self.assertEqual(len(sink.view._curves), 2)
        v = np.array([[3 + 4j] * 4], np.complex64)
        sink.work([v, 2 * v], [])
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[1].yData, 10.0)

    def test_stream_max_hold_and_runtime_switch(self):
        sink = general_sink(size=4, trace_mode="max_hold")
        sink.work([np.array([1, 5, 1, 1], np.float32)], [])
        sink.view._refresh()
        sink.work([np.array([2, 2, 2, 2], np.float32)], [])
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[0].yData, [2, 5, 2, 2])
        sink.set_trace_mode("clear")
        _app.processEvents()
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[0].yData, [2, 2, 2, 2])
        self.assertEqual(sink.trace_mode(), "clear")
        sink.set_avg_count(7)
        self.assertEqual(sink.avg_count(), 7)

    def test_reset_trace(self):
        sink = general_sink(mode="vector", size=2, trace_mode="max_hold")
        sink.work([np.array([[9, 9]], np.float32)], [])
        sink.reset_trace()
        sink.work([np.array([[1, 2]], np.float32)], [])
        sink.view._refresh()
        np.testing.assert_allclose(sink.view._curves[0].yData, [1, 2])

    def test_menu_has_trace_controls(self):
        sink = general_sink()
        texts = [a.text() for a in sink.view._plot.getViewBox().menu.actions()]
        self.assertIn("Trace mode", texts)
        self.assertIn("Reset trace", texts)



class qa_stream_trigger(gr_unittest.TestCase):
    """Trigger math, no Qt or flowgraph involved."""

    def ramp_stream(self, period=100, cycles=5):
        # sawtooth 0..0.99 so rising crossings of 0.5 are at known samples
        return (np.arange(period * cycles) % period) / float(period)

    def test_frames_aligned_with_pretrigger(self):
        x = self.ramp_stream()
        t = StreamTrigger(40, 1, np.float32, level=0.5, pre=0.25)
        frames = t.feed(x[None, :])
        self.assertGreaterEqual(len(frames), 4)
        for f in frames:
            self.assertEqual(f.shape, (1, 40))
            self.assertLess(f[0, 9], 0.5)        # sample before the trigger point
            self.assertGreaterEqual(f[0, 10], 0.5)  # trigger at index pre*size = 10

    def test_frame_spanning_calls_and_no_overlap(self):
        x = self.ramp_stream()
        t = StreamTrigger(80, 1, np.float32, level=0.5, pre=0.5)
        frames = []
        for chunk in np.array_split(x, 37):      # awkward chunk sizes
            frames += t.feed(chunk[None, :])
        ref = StreamTrigger(80, 1, np.float32, level=0.5, pre=0.5).feed(x[None, :])
        self.assertEqual(len(frames), len(ref))
        for a, b in zip(frames, ref):
            np.testing.assert_allclose(a, b)
        for f in frames:
            self.assertGreaterEqual(f[0, 40], 0.5)
            self.assertLess(f[0, 39], 0.5)

    def test_falling_slope_and_channel(self):
        x = self.ramp_stream()
        two = np.stack([np.zeros_like(x), x[::-1]])        # trigger on input 1
        t = StreamTrigger(20, 2, np.float32, level=0.5, slope="falling",
                          pre=0.0, channel=1)
        f = t.feed(two)[0]
        self.assertLessEqual(f[1, 0], 0.5)
        np.testing.assert_allclose(f[0], 0)

    def test_complex_uses_magnitude(self):
        x = np.zeros(200, np.complex64)
        x[120:] = 0.6j                           # |x| steps through 0.5 at 120
        f = StreamTrigger(20, 1, np.complex64, level=0.5, pre=0.5).feed(x[None, :])[0]
        self.assertEqual(abs(f[0, 9]), 0)
        self.assertAlmostEqual(abs(f[0, 10]), 0.6, places=6)

    def test_vector_mask(self):
        frames = np.array([[0, 0.2], [0, 0.9], [-1, 0]])
        np.testing.assert_array_equal(vector_trigger_mask(frames, 0.5), [0, 1, 0])
        np.testing.assert_array_equal(vector_trigger_mask(frames, -0.5, "falling"), [0, 0, 1])


class qa_general_sink_trigger(gr_unittest.TestCase):

    def gsmod(self):
        return sys.modules[general_sink.__module__]

    def test_normal_trigger_stream(self):
        sink = general_sink(size=40, trigger_mode="normal", trigger_level=0.5,
                            trigger_pre=0.25)
        x = ((np.arange(500) % 100) / 100.0).astype(np.float32)
        sink.work([x], [])
        sink.view._refresh()
        y = sink.view._curves[0].yData
        self.assertLess(y[9], 0.5)
        self.assertGreaterEqual(y[10], 0.5)
        self.assertGreater(sink.trigger_count(), 0)
        self.assertTrue(sink.view.status().startswith("TRIG"))

    def test_normal_no_trigger_no_update(self):
        sink = general_sink(size=10, trigger_mode="normal", trigger_level=5.0)
        sink.work([np.ones(100, np.float32)], [])
        self.assertIsNone(sink._pull())
        self.assertEqual(sink.view.status(), "ARMED")

    def test_auto_falls_back_after_timeout(self):
        mod = self.gsmod()
        old = mod.AUTO_TIMEOUT
        mod.AUTO_TIMEOUT = 0.0
        try:
            sink = general_sink(size=10, trigger_mode="auto", trigger_level=5.0)
            sink.work([np.full(10, 2.0, np.float32)], [])
            out = sink._pull()
            np.testing.assert_allclose(out[0], 2.0)
            _app.processEvents()
            self.assertEqual(sink.view.status(), "AUTO (untriggered)")
        finally:
            mod.AUTO_TIMEOUT = old

    def test_single_then_stopped(self):
        sink = general_sink(size=20, trigger_mode="normal", trigger_level=0.5)
        sink.single()
        x = ((np.arange(1000) % 50) / 50.0).astype(np.float32)
        sink.work([x], [])
        self.assertEqual(sink.run_state(), "stop")
        first = sink._pull()[0].copy()
        sink.work([np.zeros(1000, np.float32)], [])   # dropped while stopped
        self.assertIsNone(sink._pull())
        self.assertEqual(sink.view.status(), "STOPPED")
        sink.run()
        self.assertEqual(sink.run_state(), "run")
        self.assertGreaterEqual(first[5], 0.5)        # pre = 0.25 * 20

    def test_single_free_run_stream(self):
        sink = general_sink(size=8)
        sink.single()
        sink.work([np.arange(8, dtype=np.float32)], [])
        np.testing.assert_allclose(sink._pull()[0], np.arange(8))
        self.assertEqual(sink.run_state(), "stop")

    def test_vector_trigger_keeps_crossing_frames(self):
        n = 8
        sink = general_sink(mode="vector", size=n, trigger_mode="normal",
                            trigger_level=0.5, trace_mode="average", avg_count=100)
        frames = np.zeros((4, n), np.float32)
        frames[1, 3] = 1.0
        frames[3, 3] = 3.0
        sink.work([frames], [])
        out = sink._pull()[0]
        self.assertAlmostEqual(out[3], 2.0)          # average of the 2 triggered frames
        self.assertEqual(sink.trigger_count(), 2)

    def test_trigger_marker_and_drag(self):
        sink = general_sink(trigger_mode="normal", trigger_level=0.3)
        _app.processEvents()
        line = sink.view.marker_line(0)
        self.assertIsNotNone(line)
        self.assertAlmostEqual(line.value(), 0.3)
        line.setValue(0.7)
        line.sigPositionChangeFinished.emit(line)    # what a mouse drag ends with
        self.assertAlmostEqual(sink.trigger()[2], 0.7)
        sink.set_trigger_mode("free")
        _app.processEvents()
        self.assertIsNone(sink.view.marker_line(0))
        # no level line when Y is in dB (not input units)
        db = general_sink(transform="mag_db", trigger_mode="normal")
        _app.processEvents()
        self.assertIsNone(db.view.marker_line(0))

    def test_run_controls(self):
        sink = general_sink()
        texts = [w.text() for w in sink.view.findChildren(QtWidgets.QPushButton)]
        self.assertEqual(texts, ["Run", "Single", "Stop"])
        none = general_sink(run_controls=False)
        self.assertEqual(none.view.findChildren(QtWidgets.QPushButton), [])
        with self.assertRaises(ValueError):
            general_sink(trigger_mode="edge")


if __name__ == "__main__":
    import unittest
    unittest.main(verbosity=2)

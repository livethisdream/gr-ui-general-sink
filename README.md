# gr-ui-general-sink

A signal analyzer-style Qt GUI sink for GNU Radio 3.10+ with flexible input
interpretation: you tell it what the data *means* (X axis, labels, units) and get
analyzer features (markers, cursors, deltas) on any kind of plot.

## Blocks

### General Sink

**Input modes:**

- **Stream:** scalar samples; scrolls through the last *N* samples (like QT GUI Time Sink).
- **Vector:** each input item is a vector of length *N*; shows the latest vector. Use it for
  FFT output, range profiles, beam scans, antenna patterns, etc.

Float or complex input (complex plots Re and Im), multiple inputs.

**Processing** (block's *Processing* tab):

| Setting | Options |
|---|---|
| Y Transform | None, Magnitude \|x\|, Magnitude dB (20·log10\|x\|), Power dB (10·log10\|x\|) |
| Trace Mode | Clear/write, Average (N frames), Max hold, Min hold |

- Averaging and holds happen **before** the dB step (on power), so averaged noise isn't
  biased low the way averaging dB values is.
- Average is a running mean of the first N frames, then exponential with α = 1/N, like a
  spectrum analyzer's trace average.
- In vector mode every input vector is processed, not just the ones that get drawn. In
  stream mode the visible window is processed at each display update.
- With a transform, complex input plots one curve per input instead of Re/Im.
- At runtime: right-click → *Trace mode* (Clear/write, Average, Max hold, Min hold),
  *Reset trace*. Trace Mode and Averages are also live callbacks.

**Side panel** (right of the plot):

- **Run control:** Run / Single / Stop and a colored status line.
- **Markers:** one row per marker, cursor and the trigger line, in the marker's color.
  The checkbox shows or hides it without losing its settings; the readout sits underneath.
- **T2 − T1:** ΔX and ΔY when both cursors are on.
- The plot keeps short tags ("T1", "Threshold"); tick *Values on plot* to also draw the
  readouts there.
- Drag the divider to resize it; the ◀/▶ strip collapses it so the plot gets the full width.
- **Theme:** *Auto* (default) matches the window: white with the stock GNU Radio Qt sink
  colors (blue, red, green, black…) in a normal flowgraph, dark under a dark Qt theme such
  as GNU Radio's `dark.qss`. *Light* or *Dark* force it. The panel follows the window's
  own Qt theme.
- GRC *Side Panel* option: Open, Collapsed, or Off (bare plot with readouts on the plot,
  handy for several small sinks in one window).

**Web display** (block's *Display* tab):

- **Display:** *Qt window* (default), *Web browser*, or *Both*. The web view has the same
  plot, markers, cursors, side panel and Run / Single / Stop, drawn from the same state as
  the Qt window, so the two always agree.
- While the flowgraph runs it is served at `http://127.0.0.1:8090/` (the URL is printed
  at start). The main page shows every web sink in the flowgraph; `/#<sink>` shows one.
  Light/dark follows the browser. Phones get the panel below the plot.
- **Web Listen On:** *This computer only* (default). To view from another machine, use an
  SSH tunnel (`ssh -L 8090:localhost:8090 host`), or choose *All network interfaces* on a
  trusted network. There is no login yet.
- With Display = *Web browser* no Qt window is needed: set the flowgraph's *Generate
  Options* to *No GUI* to run it headless (e.g. on a Pi).
- Needs `python3-aiohttp`, only when the web display is used.
- **Editing in the browser:** drag marker lines, cursors and the trigger line (mouse or
  touch); tick a marker to show or hide it, × to remove it; **+ H / + V / + T / + Pk** add a
  horizontal or vertical marker, a cursor or a peak cursor; double-click an axis to rename
  it (`Label [units]`); the *Processing* section sets trace mode, averages and trigger mode.
  Every change shows up at once in every other browser and in the Qt window.

**Trigger and run control** (block's *Trigger* tab):

- **Trigger Mode:** *Free run* (no trigger), *Auto* (trigger, but update anyway after
  0.5 s without one), or *Normal* (update only on a trigger).
- **Level / Slope / Input:** rising or falling crossing of a level on one input (complex
  input triggers on |x|).
- **Stream mode** cuts a frame of *N* samples around each trigger, with *Pre-trigger*
  (0–1) of the frame before the trigger point. Tip: set `X Start = -pre*N/samp_rate` so the
  trigger sits at t = 0.
- **Vector mode** keeps only vectors with a point past the level (e.g. spectra with a
  peak above a threshold). Combined with *Average*, that's triggered averaging.
- **Run / Single / Stop** buttons in the side panel, with a status readout (`ARMED`,
  `TRIG'D (n)`, `AUTO (untriggered)`, `STOPPED`). *Single* captures the next trigger and
  freezes, so you can put cursors on it.
- The trigger level shows as a draggable lime line (when Y is in input units); dragging
  it moves the level. Right-click → *Trigger* switches mode.

**X axis:** point *n* is plotted at `x = X Start + n * X Step`, so the X axis can be anything:

| Plot | X Start | X Step | X Label / Units |
|---|---|---|---|
| Time (default) | `0` | `1.0/samp_rate` | Time / s |
| Sample index | `0` | `1` | Sample / (none) |
| Range bins | `r_min` | meters per bin | Range / m |
| Angle sweep | `-90` | degrees per point | Angle / deg |
| FFT (vector mode, shifted) | `-samp_rate/2` | `samp_rate/fft_len` | Frequency / Hz |

X Start and X Step are live callbacks, so a QT GUI Range can rescale the axis while it runs.

**Labels:**

- **In GRC:** X Label / X Units / Y Label / Y Units parameters. Units get automatic SI
  prefixes (`s` → `ms`, `µs`).
- **Live from the flowgraph:** set any label field to a variable (e.g. a QT GUI Entry) and
  the plot updates when the variable changes.
- **At runtime:** double-click an axis, or right-click the plot → *Edit X/Y label…*.
  Enter `Voltage [mV]` to set the label and units together.

**Markers:** up to two dotted callout lines, set on the block's *Markers* tab in GRC:

- **Horizontal** marks a Y value (e.g. a threshold); **Vertical** marks an X value (e.g. an event time).
- Each shows its value in the axis units (e.g. `Threshold: 400 mV`), with optional text.
- Marker values are live callbacks, so a QT GUI Range can move a threshold line while it runs.
- At runtime: drag a marker to move it, or right-click → *Add horizontal/vertical marker*,
  *Clear markers*.

**Trace markers:** up to two scope-style cursors (T1, T2) that sit on a trace and read out
its value, also on the *Markers* tab:

- **At X:** reads the trace at a chosen X; drag it and it snaps to the nearest sample.
- **Peak:** follows the trace's maximum as the data streams.
- Readouts use the axis units (e.g. `T1: 5 ms, 383 mV`). With both on, `T2 − T1` (ΔX, ΔY)
  is shown under the plot.
- *Trace* picks the curve in legend order (complex input *i*: `2i` = Re, `2i+1` = Im).
- At runtime: right-click → *Add trace marker*, *Add peak marker*, *Clear trace markers*.

Also: autoscale or fixed Y range, adjustable update period, GUI Hint placement. SI prefixes
are applied automatically (Hz → kHz, s → ms) except for units where they make no sense
(dB, dBm, deg, %).

Found in GRC under **Core → UI**.

## Install

Latest release: **v0.3.0** (see [CHANGELOG.md](CHANGELOG.md)). To install a release,
check out its tag first: `git checkout v0.3.0`.

```bash
sudo apt install python3-pyqtgraph
sudo apt install python3-aiohttp      # only for the web display
git clone https://github.com/livethisdream/gr-ui-general-sink.git
cd gr-ui-general-sink
mkdir build && cd build
cmake ..
make
sudo make install
sudo ldconfig
```

If `cmake` picks up the wrong Python, add `-DPYTHON_EXECUTABLE=$(which python3)`.

When installing to `/usr/local`, make sure GNU Radio can see it, e.g.
`export PYTHONPATH=/usr/local/lib/python3/dist-packages:$PYTHONPATH` (check the exact
path printed by `make install`).

## Test

```bash
cd build
ctest --output-on-failure
```

## Examples

- `examples/general_sink_spectrum_demo.grc`: vector mode as a spectrum analyzer.
  FFT power goes in; the sink applies Power dB and 20-frame averaging, with a noise-floor
  marker and a peak cursor that follows a tone slider.
- `examples/general_sink_trigger_demo.grc`: a noisy 1 kHz sine with a Normal rising
  trigger, a trigger-level slider, a t = 0 marker and Run/Single/Stop.
- `examples/general_sink_web_demo.grc`: the spectrum analyzer as a headless (No GUI)
  flowgraph with Display = Web; open `http://127.0.0.1:8090/`.
- `examples/general_sink_demo.grc`: a complex tone into the sink, with QT GUI Entry
boxes that rename the Y axis live, a threshold marker driven by a slider, a
vertical event marker, and two trace markers (one at X, one on the peak).

## Python API

```python
from gnuradio import ui_general_sink

sink = ui_general_sink.general_sink(
    itype="float", size=1024, x_start=0.0, x_step=1/32e3, name="My Plot",
    xlabel="Time", xunits="s", ylabel="Amplitude", yunits="V",
    ymin=-1, ymax=1, autoscale=False, update_time=0.1, grid=True, nconnections=1)

sink.widget              # QWidget to place in your layout
sink.set_xlabel("Range", "m")
sink.set_ylabel("Power", "dBm")
sink.set_y_axis(-100, 0)
sink.set_x_axis(10.0, 0.5)   # x = 10 + 0.5 n
sink.set_x_start(0.0)
sink.set_x_step(1.0)
sink.set_samp_rate(1e6)      # shortcut for set_x_step(1/1e6)
sink.set_update_time(0.05)
sink.set_marker(1, "h", 0.5, "Threshold")   # 'h' = Y value, 'v' = X value
sink.set_marker(2, "v", 10e-3, "Event")
sink.marker(1)                              # -> ('h', 0.5, 'Threshold')
sink.remove_marker(2)
sink.clear_markers()
sink.set_trace_marker(1, "x", 5e-3, trace=0)   # 'x' | 'peak' | 'none'
sink.set_trace_marker(2, "peak")
sink.trace_marker(1)                          # -> (x, y) at the cursor
sink.trace_marker_delta()                     # -> (dx, dy) = T2 - T1
sink.clear_trace_markers()
```

Use `mode="vector"` for vector input (`size` = vector length), and
`transform=`, `trace_mode=`, `avg_count=` for processing:

```python
sink.set_trace_mode("max_hold")   # 'clear' | 'average' | 'max_hold' | 'min_hold'
sink.set_avg_count(20)
sink.reset_trace()

sink.set_trigger(mode="normal", slope="rising", level=0.5, channel=0, pre=0.25)
sink.single()        # capture one triggered frame, then stop
sink.stop_display()  # the Stop button (stop() is GNU Radio's shutdown hook)
sink.run_state()     # 'run' | 'single' | 'stop'
sink.run()

sink.set_marker_visible(1, False)        # hide M1 (keeps its settings)
sink.set_trace_marker_visible(2, True)
sink.set_values_on_plot(True)
sink.set_panel_collapsed(True)
sink.readout("t", 1)                     # panel text for T1
```

All setters are thread-safe (they're queued onto the Qt GUI thread).

## Structure

- `plot_widget.py`: **GeneralPlot**, the Qt front end: draws a ViewModel and turns
  drags, checkboxes and menus into ViewModel calls. No GNU Radio dependency; usable on
  its own in any PyQt app. Importing the package does not load Qt.
- `trigger.py`: **StreamTrigger** (level trigger with pre-trigger, frames that span
  work() calls) and the vector-mode trigger. Pure numpy.
- `view_model.py`: **ViewModel**, all display state (X axis, labels, markers, cursors,
  readouts, status, latest frame) with change events. Pure Python; every front end draws
  from it, so they stay in sync.
- `web_server.py`, `web_protocol.py`, `web/`: the web front end (aiohttp server,
  WebSocket protocol with binary frames, and the browser page using vendored uPlot, MIT).
- `themes.py`: color themes shared by the Qt and web front ends.
- `processing.py`: **TraceProcessor**, the Y transform and trace modes. Pure numpy, no Qt
  or GNU Radio.
- `general_sink.py`: the GNU Radio block. It reads stream or vector input, runs it through
  TraceProcessor, and hands frames to GeneralPlot. New input modes only need changes here.

## Roadmap

A browser-based display for the same sink is being designed: see
[docs/web-display-design.md](docs/web-display-design.md).

## License

Copyright 2026 Neil Rogers. Licensed under the GNU General Public License v3.0 or later
(GPL-3.0-or-later), the same license as GNU Radio. See [LICENSE](LICENSE).

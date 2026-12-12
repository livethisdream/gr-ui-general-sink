# Changelog

## Unreleased

### Web display: editing (milestone M2)
- Drag markers, cursors and the trigger line in the browser (mouse or touch); dragging the
  trigger line sets the trigger level. Cursors snap to a sample when released.
- Panel: show/hide checkbox and remove button per marker and cursor; + H / + V / + T / + Pk
  / Clear buttons; *Processing* section with trace mode, averages and trigger mode.
- Double-click an axis to rename it (`Label [units]`).
- Every edit goes through the shared ViewModel, so all browsers and the Qt window update
  together. Browser input is checked on the server (finite numbers, index ranges, fixed
  option lists, text length) and anything else is ignored.
- Fixed: on-plot labels were drawn right-aligned (uPlot leaves that canvas setting), so
  they sat on the wrong side of their lines.

### Web display (milestone M1)
- New *Display* option: Qt window, Web browser, or Both. The web view shows the plot,
  markers, cursors, side panel readouts and Run / Single / Stop, from the same state as
  the Qt window. Served while the flowgraph runs (default `http://127.0.0.1:8090/`, all web
  sinks share the port); main page shows every sink, `/#<sink>` one; follows the
  browser's light/dark setting; phone layout.
- Web-only sinks need no Qt, so flowgraphs can run headless (GRC *No GUI*). New example
  `general_sink_web_demo.grc`.
- Frames go over a WebSocket as binary float32; long frames are reduced to per-pixel
  min/max so spikes survive; a slow browser skips frames instead of falling behind.
- Needs `python3-aiohttp` for the web display only.
- In the GRC block list the block is now called **General Sink** (was "QT GUI General
  Sink"), because GRC only allows blocks named "QT GUI ..." in Qt flowgraphs. Block id and
  existing flowgraphs are unchanged.

### Fixed
- The Stop button's method was named `stop()`, which is also the hook GNU Radio calls when
  a flowgraph shuts down, so ending a flowgraph froze the display. The Stop button is now
  `stop_display()`; `start()`/`stop()` are proper lifecycle hooks (they publish and
  withdraw the web display). `set_run_state("stop")` is unchanged.
- The ViewModel holds its listeners weakly, so a closed view is never kept alive.

### Internal (web display, milestone M0)
- New `ViewModel` (`view_model.py`): all display state (X axis, labels, markers,
  cursors and their readouts, status, latest frame) in pure Python with change events.
  Readout math (sampling, snapping, peak search, delta, SI formatting) moved here from
  the Qt widget.
- `GeneralPlot` now draws the ViewModel and sends user actions back to it; several
  front ends can share one model and stay in sync.
- Importing the package no longer loads Qt (needed for headless web-only flowgraphs).
- No user-visible changes; 54 tests (6 new for the model, shared views and threading).

## v0.3.0 (2026-12-10)

### Look and feel
- New *Theme* option, default *Auto*: white background, black axes and the stock GNU Radio
  Qt sink curve colors (blue, red, green, black, …), so it sits next to the other sinks.
  Under a dark Qt theme (e.g. GNU Radio's `dark.qss`) it switches to dark automatically.
  *Light* and *Dark* force a theme.
- Marker, cursor and trigger-line colors chosen per theme so they read on white or black.
- Side panel and collapse strip use the window's own Qt palette instead of fixed black.
- Bold title and axis labels like the stock sinks; legend moved to the top right with a
  background.
- New API: `theme()`.

## v0.2.0 (2026-12-10)

### Side panel
- Controls, marker toggles and readouts moved to a side panel on the right of the plot,
  resizable with a splitter and collapsible with a ◀/▶ strip.
- Run / Single / Stop in one row with a colored status line.
- One row per marker, cursor and trigger line: a color-keyed checkbox to show/hide it
  (settings kept) and its readout. T2 − T1 delta in its own section.
- Plot labels are now short tags; *Values on plot* draws the full readouts as before.
- GRC *Side Panel* option: Open / Collapsed / Off. With Off, readouts go back on the plot
  and the buttons sit under it.
- New API: `set_marker_visible`, `set_trace_marker_visible`, `set_values_on_plot`,
  `set_panel_collapsed`, `readout`.

## v0.1.0 (2026-12-10)

First release of **QT GUI General Sink**, an analyzer-style Qt GUI sink for GNU Radio 3.10+.

### Input
- **Stream mode:** scrolling view of the last *N* samples.
- **Vector mode:** one frame per input item (FFT output, range profiles, beam scans).
- Float or complex input, multiple inputs.

### Axes and labels
- General X axis: point *n* at `x = X Start + n * X Step` (time, sample index, range,
  angle, frequency...).
- X/Y labels and units editable in GRC, from flowgraph variables, or at runtime
  (double-click an axis; `Label [units]`).
- Automatic SI prefixes, except for dB, deg and %.

### Markers
- Up to two dotted horizontal/vertical callout markers with value readouts.
- Up to two trace markers (cursors) reading (x, y) at a chosen X or at the peak, with
  T2 − T1 delta.
- Draggable; right-click to add or clear.

### Processing
- Y transforms: magnitude, 20·log10|x|, 10·log10|x|.
- Trace modes: clear/write, average (N frames), max hold, min hold. Averaging and holds
  run before the dB step.

### Trigger and run control
- Free run, Auto and Normal trigger modes; rising/falling level on any input.
- Stream mode: frames cut around the trigger with adjustable pre-trigger.
- Vector mode: keeps frames that cross the level (triggered averaging).
- Run / Single / Stop buttons with status readout; draggable trigger-level line.

### Other
- Licensed under GPL-3.0-or-later.
- `GeneralPlot` widget usable without GNU Radio; `TraceProcessor` and `StreamTrigger`
  are pure numpy.
- Examples: time demo, spectrum analyzer, trigger demo.
- 39 QA tests (`ctest`).

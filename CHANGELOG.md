# Changelog

## Unreleased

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

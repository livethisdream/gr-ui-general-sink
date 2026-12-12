# Web display for General Sink: plan and design

Status: agreed (2026-12-11); M0, M1 and M2 done on `feature/web-display`, next step M3

## 1. Goal

Let General Sink show its plot in a web browser as well as (or instead of) a Qt
window, with the same analyzer features: general X axis, labels, markers,
cursors, processing, trigger and Run / Single / Stop.

What this enables:

- Viewing a flowgraph from another machine, a phone, a tablet or a classroom
  projector.
- Several people watching the same flowgraph, all in sync.
- Headless flowgraphs (no Qt at all) on a Pi or lab server, viewed remotely.

### Non-goals (for now)

- Editing or running flowgraphs in the browser (that is GRC's job).
- Replacing every gr-qtgui widget (sliders, entries). Only this sink.
- Exposing a flowgraph to the open internet. Remote access goes through an SSH
  tunnel or a gateway, not an open port.

### Prior art

- **gr-bokehgui** (GNU Radio 3.9/3.10): web sinks and widgets on a Bokeh
  server. Basic plots, no analyzer features; needs Bokeh and NodeJS.
- **GNU Radio 4 remote plotting** is still being explored (Bokeh and ImGui have
  both been discussed).
- The 2017 gr-bokehgui review suggested a generic block that runs a web server
  and streams samples over WebSockets, independent of any plotting library.
  This design follows that idea.

## 2. Architecture

Today the block has three layers: input (`general_sink.py`), processing
(`processing.py`, `trigger.py`) and the Qt widget (`plot_widget.py`). The
widget also owns the *view state*: labels, X axis, markers, cursors and their
readouts. For a second front end, that state has to move out of Qt.

```
                    ┌────────────────────────────────────────┐
 GNU Radio input ──▶│ general_sink (block)                   │
                    │  ├─ TraceProcessor / StreamTrigger     │  pure numpy
                    │  ├─ ViewModel  (NEW)                    │  pure Python
                    │  │   axes, labels, markers, cursors,   │
                    │  │   readouts, run state, theme        │
                    │  └─ frame bus: latest frame + seq      │
                    └───────────┬──────────────────┬─────────┘
                                │                  │
                     ┌──────────▼───────┐  ┌───────▼──────────────┐
                     │ Qt front end     │  │ Web front end (NEW)  │
                     │ GeneralPlot      │  │ WebServer (asyncio)  │
                     │ (pyqtgraph)      │  │  ⇅ WebSocket         │
                     └──────────────────┘  │ browser: HTML/JS     │
                                           └──────────────────────┘
```

### 2.1 ViewModel (new, UI-agnostic)

One object holds everything a front end needs to draw, and is the single source
of truth for both front ends:

- X axis (`x_start`, `x_step`, size), labels and units, Y range / autoscale.
- Markers (orientation, value, text, visible) and cursors (mode, X, trace,
  visible), including marker 0 (trigger level).
- Readout math moves here from the widget: cursor sampling and snapping, peak
  search, T2 − T1 delta, SI formatting (and the no-prefix rule for dB / deg / %).
- Run state, trigger status text, trace mode, theme request.

Changes go through methods (`set_marker`, `set_trace_marker`, ...) that update
the model and notify listeners with a small change event. The Qt widget and the
web server both subscribe. Front ends never change each other directly.

The current public API on the block stays the same; it calls the model instead
of the widget.

### 2.2 Frame bus

The block already produces one frame (list of curves) per display update. The
frame bus keeps only the **latest** frame plus a sequence number. Each front end
pulls when it is ready, so a slow browser never slows the flowgraph or the Qt
window; it just skips frames.

### 2.3 Qt front end

`GeneralPlot` becomes a pure view of the ViewModel: it draws what the model
says and sends user actions (drag, checkbox, menu) back as model calls. No
behavior change for users.

### 2.4 Web front end

- **Server**: one asyncio server per flowgraph, in a background thread, shared
  by every web-enabled sink in it. Serves the static page and one WebSocket per
  browser tab. Library: `aiohttp` (static files and WebSockets in one package;
  `python3-aiohttp` on Debian/Ubuntu). If it is missing, the block fails with a
  clear install hint, and Qt-only flowgraphs never import it.
- **Page**: plain HTML/CSS/JS shipped inside the Python package, no build step
  and no CDN at run time. Plotting with **uPlot** (MIT, ~50 kB, fast canvas
  plots), vendored into the package. Markers, cursors and drag handles are drawn
  with uPlot hooks.
- **Layout** mirrors Qt: plot on the left, collapsible side panel on the right
  (Run control, Markers, T2 − T1). Narrow screens put the panel below the plot.
- **Theme**: Auto follows the browser's light/dark setting; Light / Dark force
  it. Same color tables as Qt.

## 3. Protocol

One WebSocket per tab at `ws://host:port/ws/<sink-id>`.

### 3.1 Server → browser

- **`hello`** (JSON, on connect): protocol version, sink id and name, full
  ViewModel snapshot, curve names and colors, capabilities (read-only or not).
- **`state`** (JSON): a ViewModel change, e.g.
  `{"type":"state","path":"markers.1","value":{"orient":"h","value":0.5,"text":"Thresh","visible":true}}`.
- **`frame`** (binary), little-endian, 32-byte header:

  | Field | Type | Notes |
  |---|---|---|
  | magic | `u8[4]` | `"GSF1"` |
  | seq | `u32` | frame counter |
  | flags | `u16` | bit 0: decimated (min/max pairs) |
  | ncurves | `u16` | |
  | npoints | `u32` | per curve, after decimation |
  | x_start, x_step | `f64` | of the transmitted points |
  | data | `f32[ncurves × npoints]` | curve-major |

  After each frame, a small **`readouts`** JSON message carries the cursor readouts
  (already formatted by the ViewModel, so every viewer shows identical text).

Binary float32 keeps frames small and fast to decode (`Float32Array` view, no
parsing).

### 3.2 Browser → server

JSON commands, each checked on the server before it is applied:

- ViewModel: `add_marker`, `set_marker`, `move_marker` (`final: true` on the
  trigger line sets the trigger level), `remove_marker`, `clear_markers`,
  `set_marker_visible`, `add_trace_marker`, `move_trace_marker` (`snap`),
  `remove_trace_marker`, `clear_trace_markers`, `set_trace_marker_visible`,
  `set_xlabel`, `set_ylabel`.
- Block: `run`, `single`, `stop`, `trace_mode`, `avg_count`, `reset_trace`,
  `trigger_mode`, `trigger_level`.
- `view` (`{"width": px}`) so the server can decimate to the plot width.

Block settings shown in the browser (trace mode, trigger mode...) live in the
ViewModel as *settings* and arrive as `setting` messages.

The server applies a command to the ViewModel, which broadcasts the resulting
`state` to every viewer (including the sender). Two viewers dragging the same
marker: last write wins.

### 3.3 Rate and bandwidth

- Frames go out at the sink's update period (default 10/s, cap 30/s).
- Per client: if the previous frame has not been sent yet, the new one replaces
  it (no queue build-up).
- Decimation: when a curve has more points than ~2× the reported plot width,
  send per-pixel min/max pairs so peaks and spikes survive.
- Budget: 4096 points × 2 curves × 4 B × 20 frames/s ≈ 650 kB/s raw; with
  decimation to a 1000 px plot, ≈ 320 kB/s. Fine on a LAN; usable over a tunnel.

## 4. GRC integration

New parameters on a *Display* tab:

| Parameter | Options | Default |
|---|---|---|
| Display | Qt, Web, Both | Qt |
| Web Port | int | 8090 (shared by all sinks in the flowgraph) |
| Listen on | Local only (127.0.0.1), All interfaces (0.0.0.0) | Local only |
| Web Control | Full, View only | Full |
| Access token | string (optional) | empty |

- **Display = Web** creates no Qt widget, so the flowgraph can use GRC's
  *No GUI* option and run headless. This needs the Qt imports in
  `general_sink.py` to become lazy.
- On start, the block logs the URL, e.g.
  `General Sink "Spectrum": http://127.0.0.1:8090/#spectrum`.
- `http://host:port/` shows every web sink in the flowgraph in a grid; each
  sink also has its own URL.

## 5. Security

- Default bind is `127.0.0.1`: nothing is reachable from other machines unless
  you choose *All interfaces* or use a tunnel (`ssh -L 8090:localhost:8090 pi`).
- Optional access token: required as `?token=...` on the page and WebSocket.
- *View only* rejects all commands, for classroom or demo use.
- No authentication beyond the token and no TLS in v1: put it behind an SSH
  tunnel or a reverse proxy for anything beyond a trusted LAN.

## 6. Testing

- **Unit (pure Python)**: ViewModel changes and events, readout math (moved
  from the widget's tests), frame encode/decode, min/max decimation.
- **Server**: aiohttp test client: hello snapshot, frame delivery, commands,
  view-only rejection, token check, two clients staying in sync, slow client
  dropping frames.
- **Browser**: headless Chromium (Playwright): page loads, plot draws, a
  marker drag sends the right command, theme switch, screenshots for review.
- **Qt regression**: all existing 48 tests keep passing after the refactor.

## 7. Milestones

| # | Version | Scope |
|---|---|---|
| M0 | v0.4.0 | Refactor: ViewModel + frame bus; Qt widget becomes a view of the model; lazy Qt imports. No user-visible change. |
| M1 | v0.5.0 | Web MVP: server, binary frames, plot with axes/labels/theme, side panel with readouts, Run/Single/Stop. Markers shown but not editable. Display = Qt / Web / Both. |
| M2 | v0.6.0 | Interactive web: add/drag/toggle markers and cursors, drag trigger level, trace mode, label editing; multi-viewer sync. |
| M3 | v0.7.0 | Dashboard with all sinks, headless (No GUI) example, access token and view-only mode, phone layout. |
| M4 | later | Waterfall view, CSV/PNG export, saved marker sets. |

M0 is the riskiest step (it touches every feature) but is fully covered by the
existing tests. M1 is where the browser view first becomes useful.

## 8. Decisions (2026-12-11)

1. **Default port**: 8090, shared by all web sinks in a flowgraph.
2. **Browser control**: full control by default (the server is local-only
   unless you choose otherwise); *View only* is an option.
3. **Dependency**: `python3-aiohttp`, needed only when Display is Web or Both.
4. **Main page**: all web sinks in one grid (GUI Hint order); each sink also
   has its own URL.
5. **Plot library**: uPlot, vendored into the package.

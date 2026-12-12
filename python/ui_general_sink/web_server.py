#!/usr/bin/env python3
# Copyright 2026 Neil Rogers
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Web front end server for General Sink (aiohttp, in a background thread).

One server per (host, port), shared by every web-enabled sink in the
flowgraph. It serves the static page and one WebSocket per browser tab:

    GET /              page showing every sink (grid); /#<id> shows one
    GET /api/sinks     [{"id", "name"}]
    GET /static/...    page assets (HTML/JS/CSS, vendored uPlot)
    GET /ws/<id>       WebSocket for one sink

Per browser, a single writer task sends JSON state messages in order and the
latest frame only: if the browser falls behind, intermediate frames are
skipped, so a slow viewer never slows the flowgraph or other viewers.

Requires aiohttp (sudo apt install python3-aiohttp); imported only when a
sink uses the web display.
"""

import asyncio
import json
import logging
import math
import os
import re
import threading

try:
    from aiohttp import web, WSMsgType
except ImportError as e:                       # pragma: no cover
    raise ImportError(
        "The General Sink web display needs aiohttp: "
        "sudo apt install python3-aiohttp  (or: pip install aiohttp)") from e

from .web_protocol import encode_frame, event_json, readouts_json, snapshot

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
log = logging.getLogger("gr-ui-general-sink.web")

TRACE_MODES = ("clear", "average", "max_hold", "min_hold")
TRIGGER_MODES = ("free", "auto", "normal")
MAX_MARKER = 99          # markers 1..99 (0 is the trigger line)
MAX_CURSOR = 9


# ------------------------------------------------------------ input checks
class _Bad(Exception):
    pass


def _num(msg, key):
    v = msg.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise _Bad(key)
    return float(v)


def _int(msg, key, lo, hi):
    v = msg.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not lo <= v <= hi:
        raise _Bad(key)
    return int(v)


def _choice(msg, key, options):
    v = msg.get(key)
    if v not in options:
        raise _Bad(key)
    return v


def _text(msg, key, maxlen=80):
    v = msg.get(key, "")
    if not isinstance(v, str):
        raise _Bad(key)
    return v[:maxlen]


def _flag(msg, key):
    return bool(msg.get(key, False))


def _model_commands(model, block):
    """Commands a browser may send, as name -> handler(msg). Each handler
    checks its arguments (raising _Bad) before touching the model or block."""
    def trig_level(v):
        if "trigger_level" in block:
            block["trigger_level"](v)

    def move_marker(m):
        n = _int(m, "n", 0, MAX_MARKER)
        v = _num(m, "value")
        model.move_marker(n, v)
        if n == 0 and _flag(m, "final"):        # the trigger line: set the level
            trig_level(v)

    def clear_markers(_m):
        for n in model.markers():
            if n != 0:                          # keep the trigger line
                model.remove_marker(n)

    return {
        "add_marker": lambda m: model.set_marker(
            model.free_marker(), _choice(m, "orient", ("h", "v")), _num(m, "value"),
            _text(m, "text")),
        "set_marker": lambda m: model.set_marker(
            _int(m, "n", 1, MAX_MARKER), _choice(m, "orient", ("h", "v")),
            _num(m, "value"), _text(m, "text")),
        "move_marker": move_marker,
        "remove_marker": lambda m: model.remove_marker(_int(m, "n", 1, MAX_MARKER)),
        "clear_markers": clear_markers,
        "set_marker_visible": lambda m: model.set_marker_visible(
            _int(m, "n", 0, MAX_MARKER), _flag(m, "on")),
        "add_trace_marker": lambda m: model.set_trace_marker(
            model.free_trace_marker(), _choice(m, "mode", ("x", "peak")),
            _num(m, "x"), _int(m, "trace", 0, 1023)),
        "move_trace_marker": lambda m: model.move_trace_marker(
            _int(m, "n", 1, MAX_CURSOR), _num(m, "x"), snap=_flag(m, "snap")),
        "remove_trace_marker": lambda m: model.remove_trace_marker(_int(m, "n", 1, MAX_CURSOR)),
        "clear_trace_markers": lambda m: model.clear_trace_markers(),
        "set_trace_marker_visible": lambda m: model.set_trace_marker_visible(
            _int(m, "n", 1, MAX_CURSOR), _flag(m, "on")),
        "set_xlabel": lambda m: model.set_xlabel(_text(m, "text"), _text(m, "units", 20)),
        "set_ylabel": lambda m: model.set_ylabel(_text(m, "text"), _text(m, "units", 20)),
    }


def _block_commands(block):
    """Commands handled by the block (only those it offers)."""
    table = {
        "run": lambda f, m: f(), "single": lambda f, m: f(), "stop": lambda f, m: f(),
        "reset_trace": lambda f, m: f(),
        "trace_mode": lambda f, m: f(_choice(m, "value", TRACE_MODES)),
        "trigger_mode": lambda f, m: f(_choice(m, "value", TRIGGER_MODES)),
        "avg_count": lambda f, m: f(_int(m, "value", 1, 100000)),
        "trigger_level": lambda f, m: f(_num(m, "value")),
    }
    return {name: (lambda m, h=h, f=block[name]: h(f, m))
            for name, h in table.items() if name in block}


def _slug(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "sink"


class _Client:
    """One browser tab on one sink."""

    def __init__(self, ws):
        self.ws = ws
        self.width = None
        self.queue = asyncio.Queue()
        self.frame_pending = False
        self.last_seq = None

    def push_json(self, msg):
        self.queue.put_nowait(("json", msg))

    def push_frame(self):
        if not self.frame_pending:       # coalesce: only the latest frame matters
            self.frame_pending = True
            self.queue.put_nowait(("frame", None))


class _Endpoint:
    """A sink registered with the server."""

    def __init__(self, server, sink_id, model, commands, theme):
        self.server = server
        self.id = sink_id
        self.model = model
        self.commands = commands or {}
        self.theme = theme
        self.clients = set()
        self.handlers = dict(_model_commands(model, self.commands))
        self.handlers.update(_block_commands(self.commands))
        model.subscribe(self._on_model)

    # model listener: any thread -> server loop
    def _on_model(self, event, data):
        loop = self.server.loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._dispatch, event, data)

    def _dispatch(self, event, data):
        if not self.clients:
            return
        if event == "frame":
            for c in self.clients:
                c.push_frame()
            return
        msg = event_json(self.model, event, data)
        if msg is not None:
            for c in self.clients:
                c.push_json(msg)

    def close(self):
        self.model.unsubscribe(self._on_model)


class WebServer:
    _servers = {}
    _glock = threading.Lock()

    @classmethod
    def get(cls, host="127.0.0.1", port=8090):
        """The shared server for (host, port), started on first use."""
        with cls._glock:
            srv = cls._servers.get((host, port))
            if srv is None:
                srv = cls(host, port)
                srv.start()
                cls._servers[(host, port)] = srv
            return srv

    def __init__(self, host="127.0.0.1", port=8090):
        self.host = host
        self.port = int(port)
        self.loop = None
        self._endpoints = {}
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._error = None
        self._runner = None
        self._thread = None

    # ------------------------------------------------------------ lifecycle
    def start(self, timeout=10.0):
        self._thread = threading.Thread(target=self._run, name="general-sink-web",
                                        daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise RuntimeError("General Sink web server did not start")
        if self._error is not None:
            raise RuntimeError(
                f"General Sink web server could not listen on {self.host}:{self.port}: "
                f"{self._error}") from self._error

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._serve())
        except Exception as e:              # e.g. port in use
            self._error = e
            self.loop.close()
            self._ready.set()
            return
        self._ready.set()
        self.loop.run_forever()
        self.loop.close()

    async def _serve(self):
        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_get("/api/sinks", self._sinks)
        app.router.add_get("/ws/{sink_id}", self._ws)
        app.router.add_static("/static/", STATIC_DIR)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, self.host, self.port)
        await site.start()
        if self.port == 0:                   # tests: pick a free port
            self.port = site._server.sockets[0].getsockname()[1]

    def stop(self):
        """Shut the server down (tests; flowgraphs just exit)."""
        if self.loop is None:
            return
        fut = asyncio.run_coroutine_threadsafe(self._runner.cleanup(), self.loop)
        try:
            fut.result(5)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self._thread.join(5)
            with WebServer._glock:
                if WebServer._servers.get((self.host, self.port)) is self:
                    del WebServer._servers[(self.host, self.port)]

    # ------------------------------------------------------------ sinks
    def register(self, model, name="", commands=None, theme="auto"):
        """Publish a sink. commands: {'run'|'single'|'stop': callable}.
        Returns its id (unique, derived from the name)."""
        with self._lock:
            base = _slug(name)
            sink_id, k = base, 2
            while sink_id in self._endpoints:
                sink_id, k = f"{base}-{k}", k + 1
            self._endpoints[sink_id] = _Endpoint(self, sink_id, model, commands, theme)
        return sink_id

    def unregister(self, sink_id):
        with self._lock:
            ep = self._endpoints.pop(sink_id, None)
        if ep is not None:
            ep.close()

    def url(self, sink_id=None):
        host = self.host if self.host not in ("0.0.0.0", "", "::") else "localhost"
        return f"http://{host}:{self.port}/" + (f"#{sink_id}" if sink_id else "")

    # ------------------------------------------------------------ handlers
    async def _index(self, request):
        return web.FileResponse(os.path.join(STATIC_DIR, "index.html"))

    async def _sinks(self, request):
        with self._lock:
            items = [{"id": i, "name": ep.model.name or i}
                     for i, ep in self._endpoints.items()]
        return web.json_response(items)

    async def _ws(self, request):
        ep = self._endpoints.get(request.match_info["sink_id"])
        if ep is None:
            raise web.HTTPNotFound(text="no such sink")
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1 << 20)
        await ws.prepare(request)
        client = _Client(ws)
        client.push_json(snapshot(ep.model, ep.id, controls="run" in ep.commands,
                                  theme=ep.theme))
        if ep.model.frame()[0] > 0:
            client.push_frame()
        ep.clients.add(client)
        writer = asyncio.ensure_future(self._writer(ep, client))
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    self._command(ep, client, msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            ep.clients.discard(client)
            writer.cancel()
        return ws

    async def _writer(self, ep, client):
        try:
            while True:
                kind, msg = await client.queue.get()
                if kind == "json":
                    await client.ws.send_str(json.dumps(msg))
                    continue
                client.frame_pending = False
                seq, ys = ep.model.frame()
                if seq == client.last_seq:
                    continue
                client.last_seq = seq
                x0, dx = ep.model.x_axis()
                await client.ws.send_bytes(encode_frame(seq, ys, x0, dx, client.width))
                if ep.model.trace_markers():
                    await client.ws.send_str(json.dumps(readouts_json(ep.model)))
        except (asyncio.CancelledError, ConnectionResetError):
            pass

    def _command(self, ep, client, text):
        """One message from a browser. Unknown or malformed commands are
        ignored; changes reach every viewer through the model's events."""
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        if cmd == "view":
            w = msg.get("width")
            client.width = (int(w) if isinstance(w, (int, float)) and not isinstance(w, bool)
                            and 0 < w < 100000 else None)
            client.last_seq = None           # resend at the new width
            client.push_frame()
            return
        handler = ep.handlers.get(cmd)
        if handler is None:
            return
        try:
            handler(msg)
        except _Bad as e:
            log.debug("ignored %s: bad %s", cmd, e)
        except Exception:                    # never let a command kill the socket
            log.exception("command %s failed", cmd)

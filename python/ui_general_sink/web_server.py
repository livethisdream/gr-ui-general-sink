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
_COMMANDS = ("run", "single", "stop")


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
        client.push_json(snapshot(ep.model, ep.id, controls=bool(ep.commands),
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
        try:
            msg = json.loads(text)
        except ValueError:
            return
        cmd = msg.get("cmd")
        if cmd == "view":
            w = msg.get("width")
            client.width = int(w) if isinstance(w, (int, float)) and w > 0 else None
            client.last_seq = None           # resend at the new width
            client.push_frame()
        elif cmd in _COMMANDS and cmd in ep.commands:
            ep.commands[cmd]()

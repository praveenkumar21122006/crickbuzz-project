#!/usr/bin/env python3
"""ASGI entrypoint for deploying Krikbuzz Live on Vercel.

The realtime engine lives in ``server.py`` (stdlib-only asyncio + SQLite and
RFC6455 WebSockets).  Vercel's Python runtime wants an ASGI application, so
this module wraps that engine in a small FastAPI app:

* HTTP requests are bridged into ``server.handle_http`` (so every REST route,
  auth check, rate limit and validation rule behaves exactly like the
  self-hosted server).
* ``/ws`` is served through FastAPI's native WebSocket support and shares the
  same ``server.hub`` so live balls, chat, predictions and over-complete
  events reach connected browsers.
* The demo match simulator is driven by wall-clock time.  Serverless
  instances can be frozen between requests, so each request first generates
  any balls that became due while the instance was asleep, and a small ticker
  keeps producing them every BALL_INTERVAL seconds while the instance is warm.

Storage on Vercel is the instance-local ``/tmp`` filesystem, which is perfect
for a live demo (the admin user and demo match are seeded on first use) but is
ephemeral: a cold start or a different function instance starts from a fresh
database.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Vercel Functions have a read-only project filesystem; /tmp is writable.
# Configure the database path before importing the engine module.
if os.environ.get("VERCEL"):
    os.environ["DB_PATH"] = os.environ.get("DB_PATH") or "/tmp/krikbuzz.db"

import server as core  # noqa: E402  (env vars must be set before import)

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import RedirectResponse  # noqa: E402

# Friendly extension-less URLs (the CDN serves the .html files).  The local
# stdlib server rewrites these inside serve_static(); on Vercel the static
# files live on the CDN, so the function redirects to the .html file instead
# (vercel.json also declares rewrites for these paths).
_CLEAN_URLS = {
    "/index": "/index.html",
    "/match": "/match.html",
    "/leaderboard": "/leaderboard.html",
    "/stats": "/stats.html",
    "/insights": "/insights.html",
    "/how-it-works": "/how-it-works.html",
    "/about": "/about.html",
    "/profile": "/profile.html",
}

# ---------------------------------------------------------------------------
# HTTP bridge: ASGI Request -> raw HTTP for server.handle_http -> Response
# ---------------------------------------------------------------------------

_HOP_BY_HOP = {
    "connection",
    "content-length",
    "transfer-encoding",
    "date",
    "server",
    "keep-alive",
}


class _MemoryWriter:
    """Minimal asyncio.StreamWriter look-alike that captures written bytes."""

    def __init__(self) -> None:
        self.chunks: List[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.chunks.append(bytes(data))

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        if name == "peername":
            return ("127.0.0.1", 0)
        return default

    def getvalue(self) -> bytes:
        return b"".join(self.chunks)


def _parse_raw_response(raw: bytes) -> Tuple[int, Dict[str, str], bytes]:
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        head, body = raw, b""
    lines = head.decode("iso-8859-1").split("\r\n")
    status = 500
    try:
        status = int(lines[0].split(" ", 2)[1])
    except Exception:
        pass
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip()] = value.strip()
    return status, headers, body


async def _call_core_http(
    method: str, target: str, headers: Dict[str, str], body: bytes
) -> Tuple[int, Dict[str, str], bytes]:
    """Run one request through the stdlib server's HTTP handler in memory."""
    header_lines: List[str] = []
    for key, value in headers.items():
        if key.lower() in ("content-length", "connection", "transfer-encoding", "upgrade", "keep-alive", "expect", "te", "host"):
            continue
        header_lines.append(f"{key}: {value}")
    header_lines.append(f"Content-Length: {len(body)}")
    raw_request = (
        f"{method} {target} HTTP/1.1\r\n" + "\r\n".join(header_lines) + "\r\n\r\n"
    ).encode("iso-8859-1") + body

    reader = asyncio.StreamReader()
    reader.feed_data(raw_request)
    reader.feed_eof()
    writer = _MemoryWriter()
    await core.handle_http(reader, writer)  # type: ignore[arg-type]
    return _parse_raw_response(writer.getvalue())


# ---------------------------------------------------------------------------
# WebSocket bridge: FastAPI WebSocket <-> server.hub / server.ws_send_text
# ---------------------------------------------------------------------------


class _ASGIWebSocketWriter:
    """StreamWriter-like adapter that turns RFC6455 frames into ASGI sends."""

    def __init__(self, websocket: WebSocket) -> None:
        self.websocket = websocket
        self.buffer = bytearray()
        self.pending_text: List[str] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)
        while True:
            if len(self.buffer) < 2:
                return
            opcode = self.buffer[0] & 0x0F
            length = self.buffer[1] & 0x7F
            pos = 2
            if length == 126:
                if len(self.buffer) < 4:
                    return
                length = int.from_bytes(self.buffer[2:4], "big")
                pos = 4
            elif length == 127:
                if len(self.buffer) < 10:
                    return
                length = int.from_bytes(self.buffer[2:10], "big")
                pos = 10
            if len(self.buffer) < pos + length:
                return
            payload = bytes(self.buffer[pos:pos + length])
            del self.buffer[:pos + length]
            if opcode == 0x1:  # text frame
                self.pending_text.append(payload.decode("utf-8", "replace"))
            elif opcode == 0x8:  # close frame
                self.closed = True
            # Pings/pongs/continuations are not emitted by server.ws_send_*.

    async def drain(self) -> None:
        while self.pending_text:
            text = self.pending_text.pop(0)
            if not self.closed:
                await self.websocket.send_text(text)

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None

    def get_extra_info(self, name: str, default: Any = None) -> Any:
        return default


async def _serve_websocket(websocket: WebSocket, match_id: str, since: int) -> None:
    await websocket.accept()
    writer = _ASGIWebSocketWriter(websocket)
    client = core.WSClient(writer=writer, match_id=match_id)  # type: ignore[arg-type]
    await core.hub.add(match_id, client)
    sender: Optional[asyncio.Task] = None
    try:
        # Replay missed balls before starting the live sender task, exactly like
        # server.handle_ws, so broadcasts queued during replay arrive in order.
        for ball in core.get_balls_since(match_id, since):
            msg = dict(ball)
            msg["type"] = "ball"
            msg["replay"] = True
            msg["state"] = core.compute_score_state(match_id, ball["seq"])
            await core.ws_send_text(writer, core.json_dumps(msg))  # type: ignore[arg-type]
        latest = core.last_ball_row(match_id)
        await core.ws_send_text(writer, core.json_dumps({  # type: ignore[arg-type]
            "type": "hello",
            "matchId": match_id,
            "since": since,
            "latestSeq": latest["seq"] if latest else 0,
            "state": core.compute_score_state(match_id),
        }))
        sender = asyncio.create_task(core.ws_client_sender(client))
        while not client.closed:
            try:
                message = await websocket.receive()
            except WebSocketDisconnect:
                break
            except Exception:
                break
            # Client -> server payloads are ignored; chat goes through REST.
            if message.get("type") == "websocket.disconnect":
                break
    finally:
        client.closed = True
        if sender is not None:
            sender.cancel()
            try:
                await sender
            except BaseException:
                pass
        await core.hub.remove(match_id, client)
        try:
            await websocket.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Serverless-friendly demo simulator
# ---------------------------------------------------------------------------

_MAX_CATCHUP_BALLS = 12
_TICK_SECONDS = 0.5
_demo_tick_lock: Optional[asyncio.Lock] = None


def _tick_lock() -> asyncio.Lock:
    global _demo_tick_lock
    if _demo_tick_lock is None:
        _demo_tick_lock = asyncio.Lock()
    return _demo_tick_lock


def _parse_ts(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        return dt.timestamp()
    except Exception:
        return None


async def _tick_demo() -> None:
    """Emit demo balls for every BALL_INTERVAL slot that has become due.

    The ticker task registered in ``server._sim_tasks['demo']`` is marked with
    ``_kb_lazy``.  If an admin stops the simulator (or replaces it with the
    regular loop via the /simulate endpoint), this function becomes a no-op,
    preserving the admin controls.
    """
    async with _tick_lock():
        task = core._sim_tasks.get("demo")
        if task is None or task.done() or not getattr(task, "_kb_lazy", False):
            return
        if core.get_match("demo") is None:
            return
        interval = max(0.5, float(core.BALL_INTERVAL))
        now = time.time()
        last = core.last_ball_row("demo")
        if last is None:
            due = 1
        else:
            last_ts = _parse_ts(last["created_at"])
            if last_ts is None:
                last_ts = now - interval
            due = int((now - last_ts) // interval)
            if due <= 0:
                return
        for _ in range(min(due, _MAX_CATCHUP_BALLS)):
            await core.simulate_one_ball("demo")


async def _lazy_demo_loop() -> None:
    while True:
        try:
            await _tick_demo()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive logging
            print(f"[vercel-sim] tick error: {exc}")
        await asyncio.sleep(_TICK_SECONDS)


async def _ensure_demo_ticker() -> None:
    """Start the lazy demo ticker once per instance unless an admin stopped it."""
    if core._sim_tasks.get("demo") is not None:
        return
    async with core._sim_lock:
        if core._sim_tasks.get("demo") is not None:
            return
        task = asyncio.create_task(_lazy_demo_loop(), name="vercel-sim-demo")
        setattr(task, "_kb_lazy", True)
        core._sim_tasks["demo"] = task


async def _prepare_demo() -> None:
    try:
        await _ensure_demo_ticker()
        await _tick_demo()
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # pragma: no cover - defensive logging
        print(f"[vercel-sim] prepare error: {exc}")


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(_: FastAPI):
    core.init_db()
    await _ensure_demo_ticker()
    try:
        yield
    finally:
        task = core._sim_tasks.get("demo")
        if task is not None and getattr(task, "_kb_lazy", False):
            task.cancel()
            core._sim_tasks.pop("demo", None)


app = FastAPI(
    title="Krikbuzz Live",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    match_id = websocket.query_params.get("matchId", "")
    since_raw = websocket.query_params.get("since", "-1")
    try:
        since = int(since_raw)
    except Exception:
        since = -1
    if core.get_match(match_id) is None:
        await websocket.close(code=1008)
        return
    await _prepare_demo()
    await _serve_websocket(websocket, match_id, since)


@app.api_route(
    "/{full_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
)
async def catch_all(request: Request, full_path: str) -> Response:
    await _prepare_demo()
    target = request.url.path
    if request.url.query:
        target = f"{target}?{request.url.query}"
    clean = _CLEAN_URLS.get(request.url.path)
    if clean and request.method in ("GET", "HEAD"):
        suffix = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=clean + suffix, status_code=307)
    body = await request.body()
    headers = {key: value for key, value in request.headers.items()}
    try:
        status, resp_headers, resp_body = await _call_core_http(
            request.method, target, headers, body
        )
    except Exception as exc:  # pragma: no cover - defensive
        return Response(
            content=(
                '{"error":"Internal server error","detail":'
                + core.json_dumps(str(exc))
                + "}"
            ),
            status_code=500,
            media_type="application/json",
        )
    out_headers = {
        key: value
        for key, value in resp_headers.items()
        if key.lower() not in _HOP_BY_HOP
    }
    return Response(content=resp_body, status_code=status, headers=out_headers)


# Initialise storage at import time as well: the runtime may serve a request
# before (or without) an ASGI lifespan startup event.
if os.environ.get("VERCEL"):
    core.init_db()

"""FastAPI server: browser call simulator + operator view (plan V5 §4.1).

One WebSocket (``/ws``) carries the call. Control messages are JSON; a retailer utterance is
one binary frame holding a 16 kHz mono PCM16 WAV (push-to-talk release). For every agent
turn the server sends one JSON ``turn`` header, then ``audio_segments`` binary WAV frames
(one per sentence). The browser reports ``playback_finished`` only after *all* segments of
a summary played to their natural end, and ``playback_cancelled`` on stop / barge-in.

Client -> server (JSON):
  {"type": "start", "mode": "outbound", "retailer_id": "R063"}
  {"type": "start", "mode": "inbound", "account_token": "<simulated account token>"}
  {"type": "text", "text": "..."}
  {"type": "playback_finished" | "playback_cancelled", "utterance_id": "...", "generation": 1}
  {"type": "hangup"}
Server -> client (JSON): ready | turn (+ binary frames) | ended | error

All work runs on one worker thread: SQLite and the models are never used concurrently.
The server is meant for localhost (microphone access needs localhost or HTTPS, and the
demo admin endpoints have no authentication).
"""

from __future__ import annotations

import asyncio
import functools
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.websockets import WebSocketDisconnect, WebSocketState

from app.server.runtime import CallError, DemoRuntime, TurnPayload

WEB = Path(__file__).resolve().parents[1] / "web"


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool


class TimeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at: str


def create_app(runtime_factory: Callable[[], DemoRuntime]) -> FastAPI:
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="demo-runtime")
    state: dict = {"runtime": None, "owner": None}

    async def run(fn, *args, **kwargs):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(executor, functools.partial(fn, *args, **kwargs))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state["runtime"] = await run(runtime_factory)   # models load once, on the worker
        try:
            yield
        finally:
            rt: DemoRuntime = state["runtime"]
            if rt is not None and rt.call is not None:
                await run(rt.hangup, "server_shutdown")
            executor.shutdown(wait=True)

    app = FastAPI(title="Marico retail assistant demo", lifespan=lifespan, docs_url=None,
                  redoc_url=None)
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    def rt() -> DemoRuntime:
        return state["runtime"]

    async def call_api(fn, *args, **kwargs):
        try:
            return await run(fn, *args, **kwargs)
        except CallError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ------------------------------------------------------------------ pages and REST

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/api/status")
    async def status():
        return await run(rt().status)

    @app.get("/api/plan")
    async def plan():
        return await run(rt().plan)

    @app.get("/api/accounts")
    async def accounts():
        return await run(rt().accounts)

    @app.get("/api/operator")
    async def operator():
        return await run(rt().operator)

    @app.get("/api/sessions/{session_id}/transcript")
    async def transcript(session_id: str):
        return await call_api(rt().transcript, session_id)

    @app.post("/api/admin/reset")
    async def reset(body: ResetRequest):
        if not body.confirm:
            raise HTTPException(status_code=400, detail="reset needs confirm=true")
        await call_api(rt().reset)
        state["owner"] = None
        return {"ok": True}

    @app.post("/api/admin/time")
    async def set_time(body: TimeRequest):
        await call_api(rt().set_time, body.at)
        return {"ok": True, "sim_time": rt().clock.iso()}

    # ------------------------------------------------------------------ call socket

    @app.websocket("/ws")
    async def call_socket(ws: WebSocket):
        if not _same_origin(ws):
            await ws.close(code=1008)
            return
        await ws.accept()
        me = uuid.uuid4().hex
        await ws.send_json({"type": "ready", **(await run(rt().status))})
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                try:
                    await _handle(ws, me, message)
                except CallError as exc:
                    await ws.send_json({"type": "error", "message": str(exc)})
        except WebSocketDisconnect:
            pass
        finally:
            if state["owner"] == me:      # a call left open by this browser ends here
                state["owner"] = None
                await run(rt().hangup, "disconnect")

    async def _handle(ws: WebSocket, me: str, message: dict) -> None:
        runtime = rt()
        if message.get("bytes") is not None:
            _require_owner(me)
            payload = await run(runtime.on_audio, message["bytes"])
            await _send_turn(ws, payload)
            return
        try:
            data = json.loads(message.get("text") or "")
        except json.JSONDecodeError as exc:
            raise CallError("malformed message") from exc
        if not isinstance(data, dict):
            raise CallError("malformed message")
        kind = data.get("type")
        if kind == "start":
            payload = await run(runtime.start_call, str(data.get("mode", "")),
                                retailer_id=data.get("retailer_id"),
                                account_token=data.get("account_token"))
            state["owner"] = me
            await _send_turn(ws, payload)
            return
        if kind == "status":
            await ws.send_json({"type": "status", **(await run(runtime.status))})
            return
        _require_owner(me)
        if kind == "text":
            payload = await run(runtime.on_text, str(data.get("text", "")))
        elif kind in ("playback_finished", "playback_cancelled"):
            fn = runtime.playback_finished if kind == "playback_finished" else runtime.playback_cancelled
            try:
                generation = int(data.get("generation"))
            except (TypeError, ValueError) as exc:
                raise CallError("playback event needs utterance_id and generation") from exc
            payload = await run(fn, str(data.get("utterance_id", "")), generation)
        elif kind == "hangup":
            ended = await run(runtime.hangup, "client_hangup")
            state["owner"] = None
            await ws.send_json({"type": "ended", "reason": "hangup", **ended})
            return
        else:
            raise CallError(f"unknown message type {kind!r}")
        await _send_turn(ws, payload)

    def _require_owner(me: str) -> None:
        if state["owner"] != me:
            raise CallError("no active call on this connection")

    async def _send_turn(ws: WebSocket, payload: TurnPayload) -> None:
        await ws.send_json({**payload.header, "audio_segments": len(payload.audio)})
        for wav in payload.audio:
            await ws.send_bytes(wav)
        ended = await run(rt().finish_if_closed)
        if ended is not None:
            state["owner"] = None
            if ws.application_state == WebSocketState.CONNECTED:
                await ws.send_json({"type": "ended", "reason": "call_closed", **ended})

    @app.exception_handler(CallError)
    async def call_error(_, exc: CallError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    return app


def _same_origin(ws: WebSocket) -> bool:
    """Refuse cross-site WebSocket use (a page on another origin driving the demo)."""
    origin = ws.headers.get("origin")
    if origin is None:
        return True                                   # non-browser client (tests, scripts)
    host = ws.headers.get("host", "")
    return origin in (f"http://{host}", f"https://{host}")

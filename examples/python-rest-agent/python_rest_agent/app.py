"""Starlette app speaking cord-rest/1 on POST /cord/turns (section 21)."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from .events import run_events

TOKEN_ENV = "PYTHON_REST_AGENT_TOKEN"
MAX_BODY_BYTES = 1_048_576
MAX_TEXT_CHARS = 8192
MAX_SEEN_TURNS = 1024

# A bounded in-memory replay cache. Twring always retries with the same
# Idempotency-Key (the turn_id), and a repeated turn must never run twice.
_seen: deque[str] = deque(maxlen=MAX_SEEN_TURNS)
_seen_ids: set[str] = set()


def remember_turn(turn_id: str) -> bool:
    """Return True for a new turn, False for one already accepted."""
    if turn_id in _seen_ids:
        return False
    if len(_seen) == MAX_SEEN_TURNS:
        _seen_ids.discard(_seen.popleft())
    _seen.append(turn_id)
    _seen_ids.add(turn_id)
    return True


def authorised(request: Request) -> bool:
    expected = os.environ.get(TOKEN_ENV, "")
    header = request.headers.get("authorization", "")
    if not expected or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer ") :], expected)


def validate(payload: Any) -> str | None:
    """Return a short error string, or None for a well-formed turn."""
    if not isinstance(payload, dict):
        return "body must be a JSON object"
    if payload.get("protocol") != "cord-rest/1":
        return "unsupported protocol"
    for field in ("session_id", "call_id", "turn_id"):
        value = payload.get(field)
        if not isinstance(value, str) or not value or len(value) > 128:
            return f"invalid {field}"
    text = payload.get("text")
    if not isinstance(text, str) or len(text) > MAX_TEXT_CHARS:
        return "invalid text"
    return None


async def turns(request: Request) -> Response:
    if not authorised(request):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        return JSONResponse({"error": "body too large"}, status_code=413)
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    problem = validate(payload)
    if problem:
        return JSONResponse({"error": problem}, status_code=400)

    turn_id = payload["turn_id"]
    key = request.headers.get("idempotency-key")
    if key != turn_id:
        return JSONResponse({"error": "idempotency-key must equal turn_id"}, status_code=400)
    if not remember_turn(turn_id):
        return JSONResponse({"error": "duplicate turn_id"}, status_code=409)

    async def stream() -> AsyncIterator[bytes]:
        try:
            async for block in run_events(payload["text"], request.is_disconnected):
                yield block
        except asyncio.CancelledError:
            # The request was closed. Stop quietly; deliberately no done event.
            return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def health(request: Request) -> Response:
    return JSONResponse({"status": "ok", "protocol": "cord-rest/1"})


app = Starlette(
    routes=[
        Route("/cord/turns", turns, methods=["POST"]),
        Route("/healthz", health, methods=["GET"]),
    ]
)

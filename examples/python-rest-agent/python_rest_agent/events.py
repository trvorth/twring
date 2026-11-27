"""cord-rest/1 event bodies and SSE framing (AGENT_ADAPTER_SPEC section 21)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

# The wire contract caps one event's data at 64 KiB; keep deltas well below it.
MAX_DELTA_CHARS = 4096

IsDisconnected = Callable[[], Awaitable[bool]]


def sse(event_type: str, data: dict[str, Any], event_id: str | None = None) -> bytes:
    """Encode one SSE block. Twring fills turn_id and event_id when omitted."""
    lines = [f"event: {event_type}"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append("data: " + json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def heartbeat() -> bytes:
    """A comment line resets Twring's 30 s idle timer without sending text."""
    return b": hb\n\n"


def echo_chunks(text: str, chunk_size: int = 24) -> list[str]:
    """A deterministic stand-in for a model call: split the turn into chunks."""
    if not text:
        return ["I heard an empty turn."]
    return [text[index : index + chunk_size] for index in range(0, len(text), chunk_size)]


async def run_events(
    text: str,
    is_disconnected: IsDisconnected,
    *,
    message_id: str = "msg_1",
) -> AsyncIterator[bytes]:
    """Yield one complete turn, stopping as soon as the caller leaves.

    Cancellation is cooperative: a closed request (or an ASGI task cancelled
    by the server) makes the generator return before `done`. Twring then
    reports `connection_lost` rather than a completed answer.
    """
    yield sse("run.started", {})
    if await is_disconnected():
        return
    yield sse("text.start", {"message_id": message_id})

    for index, delta in enumerate(echo_chunks(text), start=1):
        if await is_disconnected():
            return
        yield sse(
            "text.delta",
            {"message_id": message_id, "delta": delta[:MAX_DELTA_CHARS]},
            f"evt_{index}",
        )

    if await is_disconnected():
        return
    yield sse("text.end", {"message_id": message_id})
    yield sse("done", {"status": "completed"})

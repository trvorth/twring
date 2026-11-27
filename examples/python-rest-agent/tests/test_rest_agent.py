"""Real HTTP-level tests against the Starlette app (no external services)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from python_rest_agent.app import TOKEN_ENV, app
from python_rest_agent.events import run_events

TOKEN = "example-test-token"


@pytest.fixture(autouse=True)
def bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TOKEN_ENV, TOKEN)


def turn(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "protocol": "cord-rest/1",
        "session_id": "call_demo",
        "call_id": "call_demo",
        "turn_id": "turn_1",
        "text": "This is a minimal Python agent that speaks the cord-rest protocol.",
        "started_at": "2026-09-27T10:00:00.000Z",
        "committed_at": "2026-09-27T10:00:01.200Z",
    }
    payload.update(overrides)
    return payload


def request(
    payload: object, *, token: str | None = TOKEN, key: object = "turn_1"
) -> httpx.Response:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Idempotency-Key"] = str(key)

    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/cord/turns", json=payload, headers=headers)

    return asyncio.run(send())


def post(
    payload: dict[str, object], *, token: str = TOKEN, key: object = "turn_1"
) -> httpx.Response:
    return request(payload, token=token, key=key)


def parse_sse(body: str) -> list[tuple[str, dict[str, object], str | None]]:
    blocks: list[tuple[str, dict[str, object], str | None]] = []
    for raw in body.strip().split("\n\n"):
        fields: dict[str, str] = {}
        for line in raw.splitlines():
            if line.startswith(":"):
                continue
            name, separator, value = line.partition(": ")
            if separator:
                fields[name] = value
        if "event" in fields and "data" in fields:
            blocks.append((fields["event"], json.loads(fields["data"]), fields.get("id")))
    return blocks


def test_health() -> None:
    async def get_health() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.get("/healthz")

    response = asyncio.run(get_health())
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "protocol": "cord-rest/1"}


def test_missing_bearer_token_is_401() -> None:
    assert request(turn(), token=None).status_code == 401


def test_wrong_bearer_token_is_401() -> None:
    assert post(turn(), token="not-the-token").status_code == 401


def test_bad_protocol_is_400() -> None:
    response = post(turn(protocol="not-cord-rest/1"))
    assert response.status_code == 400
    assert response.json()["error"] == "unsupported protocol"


def test_missing_turn_field_is_400() -> None:
    payload = turn()
    del payload["turn_id"]
    assert post(payload).status_code == 400


def test_idempotency_key_must_match_turn_id() -> None:
    assert post(turn(), key="some-other-key").status_code == 400


def test_repeated_turn_id_is_409() -> None:
    assert post(turn(turn_id="turn_dup"), key="turn_dup").status_code == 200
    second = post(turn(turn_id="turn_dup"), key="turn_dup")
    assert second.status_code == 409


def test_sse_event_sequence_is_exact() -> None:
    payload = turn(turn_id="turn_stream")
    response = post(payload, key="turn_stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    blocks = parse_sse(response.text)
    types = [block[0] for block in blocks]
    assert types[0] == "run.started"
    assert types[1] == "text.start"
    assert types[-2:] == ["text.end", "done"]
    assert set(types[2:-2]) == {"text.delta"}
    assert blocks[-1][1] == {"status": "completed"}
    deltas = [str(block[1]["delta"]) for block in blocks[2:-2]]
    assert "".join(deltas) == payload["text"]
    assert all(block[2] is not None for block in blocks[2:-2])


def test_disconnect_stops_before_done() -> None:
    async def scenario() -> list[tuple[str, dict[str, object], str | None]]:
        checks = 0

        async def disconnected() -> bool:
            nonlocal checks
            checks += 1
            # Close after run.started has been written but before text.start.
            return checks >= 2

        chunks = [chunk async for chunk in run_events("a longer turn", disconnected)]
        return parse_sse(b"".join(chunks).decode("utf-8"))

    blocks = asyncio.run(scenario())
    assert [block[0] for block in blocks] == ["run.started", "text.start"]
    assert "done" not in [block[0] for block in blocks]

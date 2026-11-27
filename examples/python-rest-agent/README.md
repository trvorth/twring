# Python REST agent example

A minimal Python agent that speaks `cord-rest/1`, Twring's HTTP + SSE agent
protocol ([section 21 of the Agent Adapter Spec](../../docs/AGENT_ADAPTER_SPEC.md#21-cord-rest1-wire-protocol-as-built)).
It listens for `POST /cord/turns`, checks the bearer token, and streams a reply
as `run.started` -> `text.start` -> `text.delta` (several) -> `text.end` ->
`done`. The "brain" here is an echo split into short chunks, so the example is
fully offline and deterministic. Replace `echo_chunks()` in
`python_rest_agent/events.py` with a model call to make it useful.

No build step and no Node toolchain are needed for the agent itself.

## Run it

Python 3.10 or newer is required. From this directory:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
PYTHON_REST_AGENT_TOKEN='a-long-random-secret' python serve.py
```

`serve.py` is the one-command start. It refuses to run without
`PYTHON_REST_AGENT_TOKEN` and binds `127.0.0.1:8790` by default, so the token
never leaves the machine.

| Env var | Default | Meaning |
| :--- | :--- | :--- |
| `PYTHON_REST_AGENT_TOKEN` | none, required | Bearer token Twring must send |
| `PYTHON_REST_AGENT_PORT` | `8790` | Local TCP port |
| `PYTHON_REST_AGENT_HOST` | `127.0.0.1` | Bind address |

## Connect it in the Twring app

Use the same token on both sides. The agent URL is
`http://127.0.0.1:8790/cord/turns` and the protocol is `cord-rest/1`.

For local development with the gateway, follow
[Connect an HTTP agent](../../docs/DEVELOPMENT.md#connect-an-http-agent-cord-rest1):
start the gateway in REST test mode and set in `apps/gateway/.env`:

```text
GATEWAY_AUDIO_TEST_MODE=rest
AGENT_REST_URL=http://127.0.0.1:8790/cord/turns
AGENT_REST_TOKEN=<same token as PYTHON_REST_AGENT_TOKEN>
```

Restart the gateway and call. With saved agents, add an agent with that URL and
bearer token, then call it by `agent_id` (see
[Saved agents](../../docs/DEVELOPMENT.md#saved-agents-milestone-7)). The agent
is contacted on the first turn, so a wrong token ends that call with
`agent_unavailable`.

Outside development the gateway requires an `https://` URL on a public host,
and a token of at least 16 characters. Put this example behind a TLS reverse
proxy before exposing it; do not bind it to a public interface directly.

## Try one turn by hand

`docs/REST_QUICKSTART.md` has the full curl recipe. Point it at port 8790 and
keep the same `Idempotency-Key` as the request's `turn_id`:

```sh
curl --fail-with-body -sS -N http://127.0.0.1:8790/cord/turns \
  -H 'Authorization: Bearer <same token>' \
  -H 'Content-Type: application/json' \
  -H 'Accept: text/event-stream, application/json' \
  -H 'Idempotency-Key: turn_1' \
  --data-binary '{"protocol":"cord-rest/1","session_id":"call_demo","call_id":"call_demo","turn_id":"turn_1","text":"Hello","started_at":"2026-09-27T10:00:00.000Z","committed_at":"2026-09-27T10:00:01.200Z"}'
```

`-N` disables curl's output buffering so each SSE event appears as it arrives.

## Protocol details

- **Authorization.** `Authorization: Bearer <token>`, compared in constant
  time. A missing or wrong token gets HTTP 401.
- **Validation.** The body must be a JSON object with `protocol` set to
  `cord-rest/1`, non-empty `session_id`, `call_id` and `turn_id` (128 chars at
  most) and `text` of at most 8192 characters. Bodies over 1 MiB are refused.
  The request's `Idempotency-Key` must equal `turn_id`.
- **Idempotency.** Accepted turn IDs are remembered in a bounded in-memory
  cache (last 1024). A repeat gets HTTP 409 and never runs the brain again.
  This cache is per process, so a multi-worker deployment needs a shared one.
- **Streaming.** Each SSE block carries `event:` (the event type), an `id:`
  for deltas, and `data:` (the event body as JSON). `turn_id` is omitted and
  filled in by Twring. Events end with a blank line; `done` ends the turn.
- **Cancellation.** Before each event the app checks
  `request.is_disconnected()`. A closed connection, or an ASGI task cancelled
  by the server, stops the stream without `done`, which Twring treats as a
  cancelled turn. Closing the curl request mid-stream demonstrates this.
- **Limits.** Deltas are capped at 4096 characters, below the protocol's 64 KiB
  per-event limit. `requests` are never retried by this agent.

## Tests

```sh
python -m pytest tests -q
```

The suite uses Starlette's ASGI transport, so it needs no running server, API
key or network access. It checks auth, validation, 409 replay, the exact SSE
event order and the disconnect path.

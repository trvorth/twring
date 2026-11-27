"""Start the example agent with one command: python serve.py."""

from __future__ import annotations

import os
import sys

from uvicorn import run

from python_rest_agent.app import TOKEN_ENV

HOST = os.environ.get("PYTHON_REST_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("PYTHON_REST_AGENT_PORT", "8790"))


def main() -> int:
    if not os.environ.get(TOKEN_ENV):
        print(f"Set {TOKEN_ENV} to the bearer token Twring will use.", file=sys.stderr)
        return 2
    run("python_rest_agent.app:app", host=HOST, port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

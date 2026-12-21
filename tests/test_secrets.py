"""The API key must never reach a trace or the screen, whatever OpenAI sends back.

These run the whole command with the real OpenAI adapter, answered by a fake server
that tries hard to send the key back: in headers, in the stream and in errors.
"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

import harness.cli
from harness.ai.providers.openai import OpenAIProvider
from harness.cli import main

KEY = "sk-test-do-not-leak-0123456789"


def leaky_headers(request: httpx.Request) -> dict[str, str]:
    """Every header we were sent, sent straight back, plus the two we keep."""
    return {
        **dict(request.headers),
        "x-request-id": "req_1",
        "openai-processing-ms": "5",
        "set-cookie": f"session={KEY}",
    }


def sse(*events: dict[str, Any]) -> str:
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events)


def answer(request: httpx.Request) -> httpx.Response:
    body = sse(
        {
            "type": "response.output_item.done",
            "item": {
                "type": "message",
                "id": "msg_1",
                "content": [{"type": "output_text", "text": "Hi."}],
            },
        },
        {"type": "response.completed", "response": {"status": "completed"}},
    )
    return httpx.Response(200, text=body, headers=leaky_headers(request))


def reject_key(request: httpx.Request) -> httpx.Response:
    body = {"error": {"code": "invalid_api_key", "message": f"Bad key: {KEY}"}}
    return httpx.Response(401, json=body, headers=leaky_headers(request))


def fail_in_stream(request: httpx.Request) -> httpx.Response:
    error = {"code": "server_error", "message": f"Something broke for {KEY}"}
    body = sse({"type": "response.failed", "response": {"error": error}})
    return httpx.Response(200, text=body, headers=leaky_headers(request))


def refuse_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"refused, auth was {request.headers['Authorization']}")


@pytest.mark.parametrize(
    "server", [answer, reject_key, fail_in_stream, refuse_connection]
)
def test_the_key_appears_in_no_trace_and_no_output(
    server: Any,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Failures that can be retried are, so retries are checked too, with tiny waits.
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text(
        '{"retry": {"first_wait_seconds": 0.001}}'
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setattr(
        harness.cli,
        "OpenAIProvider",
        lambda key: OpenAIProvider(key, transport=httpx.MockTransport(server)),
    )

    main(["hello", "--trace"])

    [trace] = (tmp_path / "traces").glob("*.jsonl")
    for text in (trace.read_text(encoding="utf-8"), capsys.readouterr().out):
        assert KEY not in text

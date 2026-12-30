"""The API key must never reach a trace or the screen, whatever OpenAI sends back.

These run the whole command with the real OpenAI adapter, answered by a fake server
that tries hard to send the key back: in headers, in the stream and in errors.
"""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import JsonValue

import harness.coding.session
from harness.ai.providers.openai import OpenAIProvider
from harness.cli import main

KEY = "sk-test-do-not-leak-0123456789"
# Looked for instead of a whole key, to also find a key shown in an escaped form.
KEY_PART = "do-not-leak"


type Server = Callable[[httpx.Request], httpx.Response]
type RunCommand = Callable[[str, Server], int]


def leaky_headers(request: httpx.Request) -> dict[str, str]:
    """Every header we were sent, sent straight back, plus the two we keep and one with
    the key in it."""
    return {
        **dict(request.headers),
        "x-request-id": "req_1",
        "openai-processing-ms": "5",
        "set-cookie": f"session={KEY}",
    }


def sse(*events: dict[str, JsonValue]) -> str:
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
    error: JsonValue = {"code": "server_error", "message": f"Something broke for {KEY}"}
    body = sse({"type": "response.failed", "response": {"error": error}})
    return httpx.Response(200, text=body, headers=leaky_headers(request))


def send_wrong_types(request: httpx.Request) -> httpx.Response:
    body = sse({"type": "response.output_text.delta", "delta": {"key": KEY}})
    return httpx.Response(200, text=body, headers=leaky_headers(request))


def refuse_connection(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"refused, auth was {request.headers['Authorization']}")


def answer_if_header_is_valid(request: httpx.Request) -> httpx.Response:
    """Fail as the real HTTP library does, which shows the header in its error."""
    for name, value in request.headers.raw:
        if name.lower() == b"authorization" and value != value.strip():
            raise httpx.LocalProtocolError(f"Illegal header value {value!r}")
    return answer(request)


def echo_header_as_python(request: httpx.Request) -> httpx.Response:
    header = request.headers["Authorization"].encode()
    raise httpx.ConnectError(f"refused, auth was {header!r}")


def echo_header_as_json(request: httpx.Request) -> httpx.Response:
    """A page that is not JSON as a whole, so its text is shown as it is."""
    header = json.dumps(request.headers["Authorization"])
    return httpx.Response(502, text=f"<p>Bad gateway: {header}</p>")


@pytest.fixture
def run_command(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> RunCommand:
    """Runs `harness hello --trace` with this key, answered by this server."""
    # Failures that can be retried are, so retries are checked too, with tiny waits.
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text(
        '{"retry": {"first_wait_seconds": 0.001}}'
    )
    monkeypatch.chdir(tmp_path)

    def run(key: str, server: Server) -> int:
        monkeypatch.setenv("OPENAI_API_KEY", key)
        monkeypatch.setattr(
            harness.coding.session,
            "OpenAIProvider",
            lambda key: OpenAIProvider(key, transport=httpx.MockTransport(server)),
        )
        return main(["hello", "--trace"])

    return run


@pytest.mark.parametrize(
    "server",
    [answer, reject_key, fail_in_stream, send_wrong_types, refuse_connection],
)
def test_the_key_appears_in_no_trace_and_no_output(
    server: Server,
    run_command: RunCommand,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_command(KEY, server)

    [trace] = (tmp_path / "traces").glob("*.jsonl")
    output = capsys.readouterr()
    for text in (trace.read_text(encoding="utf-8"), output.out, output.err):
        assert KEY_PART not in text


@pytest.mark.parametrize("server", [echo_header_as_python, echo_header_as_json])
def test_a_key_with_quotes_is_hidden_in_its_escaped_form(
    server: Server,
    run_command: RunCommand,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_command(f"""{KEY}'"\\""", server)

    [trace] = (tmp_path / "traces").glob("*.jsonl")
    output = capsys.readouterr()
    assert "[API key]" in output.out
    for text in (trace.read_text(encoding="utf-8"), output.out, output.err):
        assert KEY_PART not in text


@pytest.mark.parametrize("ending", ["\n", "\r\n", " "])
def test_space_around_the_key_is_removed(
    ending: str,
    run_command: RunCommand,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = run_command(KEY + ending, answer_if_header_is_valid)

    [trace] = (tmp_path / "traces").glob("*.jsonl")
    output = capsys.readouterr()
    for text in (trace.read_text(encoding="utf-8"), output.out, output.err):
        assert KEY_PART not in text
    assert exit_code == 0


@pytest.mark.parametrize("inside", ["\n", " ", "\x01", "\x7f", "é"])
def test_a_key_that_cannot_be_sent_is_refused_without_showing_it(
    inside: str,
    run_command: RunCommand,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run_command(f"{KEY}{inside}more", answer) == 2

    output = capsys.readouterr()
    assert "API key" in output.out
    assert KEY_PART not in output.out + output.err
    assert not (tmp_path / "traces").exists()


def test_a_key_of_only_spaces_is_refused(
    run_command: RunCommand,
) -> None:
    assert run_command(" \n", answer) == 2

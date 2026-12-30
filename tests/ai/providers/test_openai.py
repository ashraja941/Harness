import json
from collections.abc import Callable

import httpx
import pytest
from pydantic import JsonValue

from harness.ai.errors import ErrorInfo
from harness.ai.events import (
    ProviderEvent,
    ReasoningDelta,
    ReasoningFinished,
    ReasoningStarted,
    ResponseFailed,
    ResponseFinished,
    TextDelta,
    TextFinished,
    TextStarted,
    ToolCallWritingDelta,
    ToolCallWritingFinished,
    ToolCallWritingStarted,
    Usage,
)
from harness.ai.messages import (
    AssistantMessage,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.provider import ModelRequest
from harness.ai.providers.openai import OpenAIProvider, create_request_body
from harness.ai.tools import ToolSpec

READ_SPEC = ToolSpec(
    name="read",
    description="Read a file.",
    parameters={"type": "object", "properties": {"path": {"type": "string"}}},
)
REQUEST = ModelRequest(
    model="gpt-test",
    system="Be helpful.",
    messages=(UserMessage(content="What does the README say?"),),
    tools=(READ_SPEC,),
)
type Handler = Callable[[httpx.Request], httpx.Response]
"""Answers a request in place of OpenAI."""

REASONING_ITEM: dict[str, JsonValue] = {
    "type": "reasoning",
    "id": "rs_1",
    "summary": [{"type": "summary_text", "text": "I should read it."}],
    "encrypted_content": "secret",
}


# Building the request


def test_request_body_for_a_whole_conversation() -> None:
    reply = AssistantMessage(
        provider="openai",
        model="gpt-test",
        content=(
            ReasoningBlock(text="I should read it.", provider_data=REASONING_ITEM),
            TextBlock(text="Let me look.", provider_data={"phase": "commentary"}),
            ToolCallBlock(id="call_1", name="read", arguments={"path": "README.md"}),
        ),
    )
    request = REQUEST.model_copy(
        update={
            "messages": (
                *REQUEST.messages,
                reply,
                ToolResultMessage(tool_call_id="call_1", content="# Hello"),
            ),
            "effort": "low",
            "max_output_tokens": 1000,
        }
    )

    assert create_request_body(request) == {
        "model": "gpt-test",
        "instructions": "Be helpful.",
        "input": [
            {"type": "message", "role": "user", "content": "What does the README say?"},
            REASONING_ITEM,
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "Let me look."}],
                "phase": "commentary",
            },
            {
                "type": "function_call",
                "call_id": "call_1",
                "name": "read",
                "arguments": '{"path": "README.md"}',
            },
            {"type": "function_call_output", "call_id": "call_1", "output": "# Hello"},
        ],
        "tools": [
            {
                "type": "function",
                "name": "read",
                "description": "Read a file.",
                "parameters": READ_SPEC.parameters,
                "strict": False,
            }
        ],
        "reasoning": {"summary": "auto", "effort": "low"},
        "stream": True,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "max_output_tokens": 1000,
    }


def test_another_providers_data_is_not_sent() -> None:
    reply = AssistantMessage(
        provider="fake",
        model="scripted",
        content=(
            ReasoningBlock(text="Hmm.", provider_data={"signature": "abc"}),
            TextBlock(text="Hi.", provider_data={"something": "else"}),
        ),
    )
    request = REQUEST.model_copy(update={"messages": (reply,)})

    assert create_request_body(request)["input"] == [
        {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": "Hi."}],
        }
    ]


def test_reasoning_that_led_to_nothing_is_not_sent() -> None:
    reasoning = ReasoningBlock(text="Hmm.", provider_data=REASONING_ITEM)
    text = TextBlock(text="Let me look.")
    for content, sent in (((reasoning,), 0), ((reasoning, text, reasoning), 2)):
        cut_off = AssistantMessage(provider="openai", model="gpt-test", content=content)
        request = REQUEST.model_copy(update={"messages": (cut_off,)})

        items = create_request_body(request)["input"]
        assert isinstance(items, list) and len(items) == sent
        assert items[-1:] != [REASONING_ITEM]


# Reading the stream


def sse(*events: dict[str, JsonValue]) -> str:
    """A body in server-sent events format, as OpenAI sends it."""
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    )


def create_provider(
    handler: Handler, seen: list[httpx.Request] | None = None
) -> OpenAIProvider:
    def record(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    return OpenAIProvider("sk-test", transport=httpx.MockTransport(record))


def streaming(body: str) -> Handler:
    return lambda request: httpx.Response(200, text=body)


async def collect(provider: OpenAIProvider) -> list[ProviderEvent]:
    return [event async for event in provider.stream(REQUEST)]


FULL_STREAM = sse(
    {"type": "response.created", "response": {"status": "in_progress"}},
    {
        "type": "response.output_item.added",
        "item": {"type": "reasoning", "id": "rs_1", "summary": []},
    },
    {
        "type": "response.reasoning_summary_text.delta",
        "item_id": "rs_1",
        "delta": "I should read it.",
    },
    {"type": "response.output_item.done", "item": REASONING_ITEM},
    {
        "type": "response.output_item.added",
        "item": {"type": "message", "id": "msg_1", "content": []},
    },
    {"type": "response.output_text.delta", "item_id": "msg_1", "delta": "Let me "},
    {"type": "response.output_text.delta", "item_id": "msg_1", "delta": "look."},
    {
        "type": "response.output_item.done",
        "item": {
            "type": "message",
            "id": "msg_1",
            "phase": "commentary",
            "content": [{"type": "output_text", "text": "Let me look."}],
        },
    },
    {
        "type": "response.output_item.added",
        "item": {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": "read",
            "arguments": "",
        },
    },
    {
        "type": "response.function_call_arguments.delta",
        "item_id": "fc_1",
        "delta": '{"path": "READ',
    },
    {
        "type": "response.function_call_arguments.delta",
        "item_id": "fc_1",
        "delta": 'ME.md"}',
    },
    {
        "type": "response.output_item.done",
        "item": {
            "type": "function_call",
            "id": "fc_1",
            "call_id": "call_1",
            "name": "read",
            "arguments": '{"path": "README.md"}',
        },
    },
    {
        "type": "response.completed",
        "response": {
            "status": "completed",
            "usage": {
                "input_tokens": 100,
                "input_tokens_details": {"cached_tokens": 60},
                "output_tokens": 20,
            },
        },
    },
)


async def test_reads_a_whole_response() -> None:
    seen: list[httpx.Request] = []
    events = await collect(create_provider(streaming(FULL_STREAM), seen))

    assert events == [
        ReasoningStarted(),
        ReasoningDelta(text="I should read it."),
        ReasoningFinished(),
        TextStarted(),
        TextDelta(text="Let me "),
        TextDelta(text="look."),
        TextFinished(),
        ToolCallWritingStarted(id="call_1", name="read"),
        ToolCallWritingDelta(id="call_1", json_fragment='{"path": "READ'),
        ToolCallWritingDelta(id="call_1", json_fragment='ME.md"}'),
        ToolCallWritingFinished(id="call_1"),
        ResponseFinished(
            message=AssistantMessage(
                provider="openai",
                model="gpt-test",
                content=(
                    ReasoningBlock(
                        text="I should read it.", provider_data=REASONING_ITEM
                    ),
                    TextBlock(
                        text="Let me look.", provider_data={"phase": "commentary"}
                    ),
                    ToolCallBlock(
                        id="call_1", name="read", arguments={"path": "README.md"}
                    ),
                ),
            ),
            stop_reason="tool_calls",
            usage=Usage(input_tokens=100, cached_input_tokens=60, output_tokens=20),
        ),
    ]
    [request] = seen
    assert request.url == "https://api.openai.com/v1/responses"
    assert request.headers["Authorization"] == "Bearer sk-test"
    assert json.loads(request.content) == create_request_body(REQUEST)


async def test_a_reply_without_tool_calls_is_done() -> None:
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

    *_, last = await collect(create_provider(streaming(body)))

    assert isinstance(last, ResponseFinished)
    assert last.stop_reason == "done"
    assert last.message.content == (TextBlock(text="Hi."),)
    assert last.usage is None


async def test_running_out_of_output_tokens_is_max_tokens() -> None:
    body = sse(
        {
            "type": "response.output_item.added",
            "item": {"type": "message", "id": "msg_1", "content": []},
        },
        {"type": "response.output_text.delta", "item_id": "msg_1", "delta": "Once"},
        {
            "type": "response.incomplete",
            "response": {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
            },
        },
    )

    events = await collect(create_provider(streaming(body)))

    # The open message is finished before the end, as for every provider.
    assert events[:3] == [TextStarted(), TextDelta(text="Once"), TextFinished()]
    assert isinstance(events[3], ResponseFinished)
    assert events[3].stop_reason == "max_tokens"


async def test_a_failure_inside_the_stream() -> None:
    body = sse(
        {
            "type": "response.failed",
            "response": {
                "status": "failed",
                "error": {"code": "server_error", "message": "Something broke."},
            },
        }
    )

    events = await collect(create_provider(streaming(body)))

    assert events == [
        ResponseFailed(
            error=ErrorInfo(
                kind="overloaded", message="OpenAI: Something broke.", retryable=True
            )
        )
    ]


@pytest.mark.parametrize("cut_off_line", ["", 'data: {"type": "resp'])
async def test_a_stream_that_stops_early_finishes_what_it_started(
    cut_off_line: str,
) -> None:
    body = sse(
        {
            "type": "response.output_item.added",
            "item": {"type": "reasoning", "id": "rs_1", "summary": []},
        }
    )

    events = await collect(create_provider(streaming(body + cut_off_line)))

    assert events[:2] == [ReasoningStarted(), ReasoningFinished()]
    assert isinstance(events[2], ResponseFailed)
    assert events[2].error.kind == "broken_stream"
    assert events[2].error.retryable


async def test_arguments_that_are_not_json_fail_the_response() -> None:
    body = sse(
        {
            "type": "response.output_item.done",
            "item": {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "read",
                "arguments": '{"path": ',
            },
        },
        {"type": "response.completed", "response": {"status": "completed"}},
    )

    [event] = await collect(create_provider(streaming(body)))

    assert isinstance(event, ResponseFailed)
    assert "not a JSON object" in event.error.message


async def test_a_reply_cut_off_inside_a_call_is_max_tokens() -> None:
    call: dict[str, JsonValue] = {
        "type": "function_call",
        "id": "fc_1",
        "call_id": "call_1",
        "name": "read",
        "arguments": '{"path": ',
    }
    body = sse(
        {"type": "response.output_item.done", "item": REASONING_ITEM},
        {"type": "response.output_item.added", "item": call},
        {"type": "response.output_item.done", "item": call},
        {
            "type": "response.incomplete",
            "response": {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
            },
        },
    )

    started, finished, last = await collect(create_provider(streaming(body)))

    assert started == ToolCallWritingStarted(id="call_1", name="read")
    assert finished == ToolCallWritingFinished(id="call_1")
    assert isinstance(last, ResponseFinished)
    assert last.stop_reason == "max_tokens"
    assert last.message.tool_calls == ()


async def test_a_message_with_the_wrong_shape_is_still_finished() -> None:
    item: dict[str, JsonValue] = {"type": "message", "id": "msg_1", "content": []}
    broken: JsonValue = {"type": "output_text"}
    body = sse(
        {"type": "response.output_item.added", "item": item},
        {"type": "response.output_item.done", "item": item | {"content": [broken]}},
    )

    started, finished, failure = await collect(create_provider(streaming(body)))

    assert (started, finished) == (TextStarted(), TextFinished())
    assert isinstance(failure, ResponseFailed)


@pytest.mark.parametrize(
    ("event", "problem"),
    [
        ([1], "Input should be"),
        ({"type": "response.output_text.delta"}, "delta: Field required"),
        ({"type": "response.output_text.delta", "delta": {"key": "sk-test"}}, "delta:"),
        ({"type": "response.output_item.done", "item": None}, "item:"),
        ({"type": "response.completed", "response": {"usage": {}}}, "input_tokens:"),
    ],
)
async def test_an_event_with_the_wrong_shape_is_explained_without_the_key(
    event: JsonValue, problem: str
) -> None:
    body = f"data: {json.dumps(event)}\n\n"

    [failure] = await collect(create_provider(streaming(body)))

    assert isinstance(failure, ResponseFailed)
    assert "OpenAI sent something unexpected." in failure.error.message
    assert problem in failure.error.message
    assert "sk-test" not in failure.error.message


async def test_a_piece_of_an_unannounced_call_is_skipped() -> None:
    delta = "response.function_call_arguments.delta"
    body = sse(
        {"type": delta, "item_id": "fc_1", "delta": "{"},
        {"type": "response.completed", "response": {"status": "completed"}},
    )

    [event] = await collect(create_provider(streaming(body)))

    assert isinstance(event, ResponseFinished)


async def test_a_refusal_is_a_failure_and_not_an_empty_answer() -> None:
    item: dict[str, JsonValue] = {"type": "message", "id": "msg_1", "content": []}
    refusal: JsonValue = {"type": "refusal", "refusal": "I can't help with that."}
    body = sse(
        {"type": "response.output_item.added", "item": item},
        {"type": "response.output_item.done", "item": item | {"content": [refusal]}},
        {"type": "response.completed", "response": {"status": "completed"}},
    )

    assert await collect(create_provider(streaming(body))) == [
        TextStarted(),
        TextFinished(),
        ResponseFailed(
            error=ErrorInfo(
                kind="refused",
                message="OpenAI: the model refused. I can't help with that.",
                retryable=False,
            )
        ),
    ]


async def test_half_a_character_is_replaced() -> None:
    """Otherwise the message could not be saved in a trace."""
    body = sse(
        {
            "type": "response.output_item.done",
            "item": {
                "type": "function_call",
                "id": "fc_1",
                "call_id": "call_1",
                "name": "read",
                "arguments": r'{"path": "\ud83d and \ud83d\ude00"}',
            },
        },
        {"type": "response.completed", "response": {"status": "completed"}},
    )

    *_, last = await collect(create_provider(streaming(body)))

    assert isinstance(last, ResponseFinished)
    [call] = last.message.tool_calls
    assert call.arguments == {"path": "? and 😀"}


# Errors before the stream starts, and the same ones inside it


def error_reply(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> Handler:
    body = {"error": {"code": code, "message": message}}
    return lambda request: httpx.Response(status, json=body, headers=headers)


async def collect_error(
    status: int, code: str = "", headers: dict[str, str] | None = None
) -> ErrorInfo:
    provider = create_provider(error_reply(status, code, "Something.", headers))
    [event] = await collect(provider)
    assert isinstance(event, ResponseFailed)
    return event.error


async def test_a_bad_api_key() -> None:
    provider = create_provider(error_reply(401, "invalid_api_key", "Bad key."))

    assert await collect(provider) == [
        ResponseFailed(
            error=ErrorInfo(
                kind="auth", message="OpenAI answered 401: Bad key.", retryable=False
            )
        )
    ]


@pytest.mark.parametrize(
    ("status", "code", "kind", "retryable"),
    [
        (403, "unsupported_country", "auth", False),
        (429, "rate_limit_exceeded", "rate_limit", True),
        (429, "insufficient_quota", "no_credit", False),
        (400, "invalid_request_error", "bad_request", False),
        (400, "context_length_exceeded", "too_long", False),
        (500, "server_error", "overloaded", True),
        (503, "server_is_overloaded", "overloaded", True),
        (404, "model_not_found", "unknown", False),
    ],
)
async def test_each_error_reply_gets_a_kind(
    status: int, code: str, kind: str, retryable: bool
) -> None:
    error = await collect_error(status, code)

    assert (error.kind, error.retryable) == (kind, retryable)


@pytest.mark.parametrize(
    ("should_retry", "status", "retryable"),
    [("false", 500, False), ("true", 400, True), ("maybe", 500, True)],
)
async def test_openai_can_say_whether_to_retry(
    should_retry: str, status: int, retryable: bool
) -> None:
    error = await collect_error(status, headers={"x-should-retry": should_retry})

    assert error.retryable == retryable


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"retry-after-ms": "1500"}, 1.5),
        ({"retry-after": "3"}, 3.0),
        ({"retry-after-ms": "1500", "retry-after": "3"}, 1.5),
        ({"retry-after": "Wed, 01 Jan 2020 00:00:00 GMT"}, 0.0),
        ({"retry-after": "Wed, 01 Jan 2020 00:00:00 -0000"}, None),
        ({"retry-after": "soon"}, None),
        ({}, None),
    ],
)
async def test_how_long_openai_asked_us_to_wait(
    headers: dict[str, str], seconds: float | None
) -> None:
    error = await collect_error(429, "rate_limit_exceeded", headers)

    assert error.retry_after_seconds == seconds


@pytest.mark.parametrize(
    ("event", "kind"),
    [
        (
            {
                "type": "response.failed",
                "response": {"error": {"code": "context_length_exceeded"}},
            },
            "too_long",
        ),
        (
            {"type": "error", "code": "rate_limit_exceeded", "message": "Slow"},
            "rate_limit",
        ),
        (
            {"type": "error", "error": {"code": "rate_limit_exceeded"}},
            "rate_limit",
        ),
        ({"type": "error", "code": "something_new", "message": "?"}, "unknown"),
        ({"type": "error", "error": "bad gateway"}, "unknown"),
        ({"type": "response.failed", "response": {"error": "bad gateway"}}, "unknown"),
    ],
)
async def test_errors_inside_the_stream_get_the_same_kinds(
    event: dict[str, JsonValue], kind: str
) -> None:
    [failure] = await collect(create_provider(streaming(sse(event))))

    assert isinstance(failure, ResponseFailed)
    assert failure.error.kind == kind


@pytest.mark.parametrize("body", [{"error": "bad gateway"}, ["bad gateway"]])
async def test_an_error_reply_can_be_any_json(body: JsonValue) -> None:
    provider = create_provider(lambda request: httpx.Response(502, json=body))

    [event] = await collect(provider)

    assert isinstance(event, ResponseFailed)
    assert (event.error.kind, event.error.retryable) == ("overloaded", True)
    assert "bad gateway" in event.error.message


@pytest.mark.parametrize("problem", [httpx.ConnectError, httpx.DecodingError])
async def test_a_lost_connection_is_retryable(
    problem: type[httpx.RequestError],
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise problem("connection refused")

    [event] = await collect(create_provider(refuse))

    assert isinstance(event, ResponseFailed)
    assert event.error.kind == "network"
    assert event.error.retryable
    assert problem.__name__ in event.error.message


# Request id and processing time


DETAIL_HEADERS = {"x-request-id": "req_123", "openai-processing-ms": "250"}


async def test_the_end_of_a_response_says_which_request_it_was() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=FULL_STREAM, headers=DETAIL_HEADERS)

    *_, last = await collect(create_provider(reply))

    assert isinstance(last, ResponseFinished)
    assert last.request_id == "req_123"
    assert last.processing_seconds == 0.25


async def test_an_error_reply_says_which_request_it_was() -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        body = {"error": {"code": "invalid_api_key", "message": "Bad key."}}
        return httpx.Response(401, json=body, headers=DETAIL_HEADERS)

    [event] = await collect(create_provider(reply))

    assert isinstance(event, ResponseFailed)
    assert event.request_id == "req_123"

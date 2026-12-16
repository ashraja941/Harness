import json
from typing import Any

import httpx
import pytest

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
from harness.ai.openai import OpenAIProvider, create_request_body
from harness.ai.provider import ModelRequest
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
REASONING_ITEM: dict[str, Any] = {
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


# Reading the stream


def sse(*events: dict[str, Any]) -> str:
    """A body in server-sent events format, as OpenAI sends it."""
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    )


def create_provider(
    handler: Any, seen: list[httpx.Request] | None = None
) -> OpenAIProvider:
    def record(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        result: httpx.Response = handler(request)
        return result

    return OpenAIProvider("sk-test", transport=httpx.MockTransport(record))


def streaming(body: str) -> Any:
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


async def test_a_stream_that_stops_early_finishes_what_it_started() -> None:
    body = sse(
        {
            "type": "response.output_item.added",
            "item": {"type": "reasoning", "id": "rs_1", "summary": []},
        }
    )

    events = await collect(create_provider(streaming(body)))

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
        }
    )

    [event] = await collect(create_provider(streaming(body)))

    assert isinstance(event, ResponseFailed)
    assert "not a JSON object" in event.error.message


# Errors before the stream starts


def error_reply(status: int, code: str, message: str) -> Any:
    body = {"error": {"code": code, "message": message}}
    return lambda request: httpx.Response(status, json=body)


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
        (500, "server_error", "overloaded", True),
        (503, "server_is_overloaded", "overloaded", True),
        (404, "model_not_found", "unknown", False),
    ],
)
async def test_each_error_reply_gets_a_kind(
    status: int, code: str, kind: str, retryable: bool
) -> None:
    provider = create_provider(error_reply(status, code, "Something."))

    [event] = await collect(provider)

    assert isinstance(event, ResponseFailed)
    assert (event.error.kind, event.error.retryable) == (kind, retryable)


async def test_a_lost_connection_is_retryable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    [event] = await collect(create_provider(refuse))

    assert isinstance(event, ResponseFailed)
    assert event.error.kind == "network"
    assert event.error.retryable
    assert "ConnectError" in event.error.message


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


async def test_without_those_headers_the_details_are_empty() -> None:
    *_, last = await collect(create_provider(streaming(FULL_STREAM)))

    assert isinstance(last, ResponseFinished)
    assert last.request_id is None
    assert last.processing_seconds is None

"""The OpenAI adapter, using the Responses API.

This is the only file that knows OpenAI's format. It does three things:

1. `create_request_body` turns our ModelRequest into the JSON OpenAI expects.
2. `StreamReader` turns OpenAI's stream events into our ProviderEvents.
3. `OpenAIProvider` sends the request and passes each event to the reader.

Notes on prompt order and caching are in docs/context-notes.md.
"""

import email.utils
import json
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import httpx  # noqa: TID251 - an adapter is what may use it
from pydantic import BaseModel, JsonValue, ValidationError

from harness.ai.errors import ErrorInfo, ErrorKind, InvalidKeyError
from harness.ai.events import (
    BlockStarted,
    ProviderEvent,
    ReasoningDelta,
    ReasoningStarted,
    ResponseFailed,
    ResponseFinished,
    ResponseOutcome,
    StopReason,
    TextDelta,
    TextStarted,
    ToolCallWritingDelta,
    ToolCallWritingStarted,
    Usage,
    create_ending,
)
from harness.ai.json import find_problems, parse_json
from harness.ai.messages import (
    AssistantBlock,
    AssistantMessage,
    Message,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    ToolResultMessage,
    UserMessage,
)
from harness.ai.provider import ModelRequest

PROVIDER_NAME = "openai"
API_URL = "https://api.openai.com/v1/responses"

# Reasoning models can think for minutes before the next event arrives.
TIMEOUT = httpx.Timeout(10.0, read=300.0)


@dataclass(frozen=True)
class _Details:
    """What OpenAI said about the request, added to how the response ended."""

    request_id: str | None = None
    processing_seconds: float | None = None


class OpenAIProvider:
    """Streams responses from OpenAI.

    Spaces and newlines around the key are removed. Raises InvalidKeyError if what is
    left cannot be sent in a header.

    `transport` lets tests answer requests themselves instead of using the network.
    """

    name = PROVIDER_NAME

    def __init__(
        self,
        api_key: str,
        *,
        url: str = API_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = _clean_key(api_key)
        self._url = url
        self._transport = transport

    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        reader = StreamReader(request.model)
        headers = {"Authorization": f"Bearer {self._api_key}"}
        details = _Details()
        try:
            async with (
                httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT) as client,
                client.stream(
                    "POST",
                    self._url,
                    json=create_request_body(request),
                    headers=headers,
                ) as response,
            ):
                details = _read_details(response.headers)
                if response.status_code != 200:
                    await response.aread()
                    yield self._complete(_failure_from_status(response), details)
                    return
                async for data in _read_server_sent_events(response):
                    for event in reader.read(data):
                        if isinstance(event, ResponseOutcome):
                            event = self._complete(event, details)
                        yield event
                    if reader.finished:
                        return
            failure = _STOPPED_EARLY
        except json.JSONDecodeError:
            failure = _STOPPED_EARLY  # The last line was cut off.
        except ValidationError as error:
            problems = [
                f"{p.name or 'the event'}: {p.message}" for p in find_problems(error)
            ]
            failure = _failure(
                "unknown",
                f"OpenAI sent something unexpected. {'; '.join(problems)}",
                retryable=False,
            )
        except httpx.RequestError as error:
            failure = _failure(
                "network",
                f"Could not talk to OpenAI. {type(error).__name__}: {error}",
                retryable=True,
            )

        for event in reader.close_open_blocks():
            yield event
        yield self._complete(failure, details)

    def _complete(self, outcome: ResponseOutcome, details: _Details) -> ResponseOutcome:
        """Add what OpenAI said about the request, and hide the key in any error.

        Error text comes from OpenAI and from httpx, so we cannot know what is in it.
        It goes on to the screen and into traces, so the key must be taken out here.
        """
        update: dict[str, object] = {
            "request_id": details.request_id,
            "processing_seconds": details.processing_seconds,
        }
        if isinstance(outcome, ResponseFailed):
            message = _hide_key(outcome.error.message, self._api_key)
            hidden: dict[str, object] = {"message": message}
            update["error"] = outcome.error.model_copy(update=hidden)
        return outcome.model_copy(update=update)


def _clean_key(key: str) -> str:
    key = key.strip()
    if not key:
        raise InvalidKeyError("The OpenAI API key is empty.")
    if not all("!" <= character <= "~" for character in key):
        raise InvalidKeyError(
            "The OpenAI API key has a space, a line break or another character that "
            "cannot be in a key. Copy it again."
        )
    return key


def _hide_key(text: str, key: str) -> str:
    """Replace the key, also where Python or JSON escaped its quotes or backslashes."""
    for form in (key, repr(key)[1:-1], json.dumps(key)[1:-1]):
        text = text.replace(form, "[API key]")
    return text


# 1. Our request -> OpenAI's JSON


def create_request_body(request: ModelRequest) -> dict[str, JsonValue]:
    """The JSON for one request to POST /v1/responses."""
    reasoning: dict[str, JsonValue] = {"summary": "auto"}
    if request.effort is not None:
        reasoning["effort"] = request.effort

    body: dict[str, JsonValue] = {
        "model": request.model,
        "instructions": request.system,
        "input": [item for m in request.messages for item in _to_input_items(m)],
        "tools": [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                # Strict mode needs every field to be required, which ours are not.
                "strict": False,
            }
            for tool in request.tools
        ],
        "reasoning": reasoning,
        "stream": True,
        # Keep nothing on OpenAI's side. We send the whole conversation every time,
        # so reasoning has to come back to us, encrypted, to be sent again.
        "store": False,
        "include": ["reasoning.encrypted_content"],
    }
    if request.max_output_tokens is not None:
        body["max_output_tokens"] = request.max_output_tokens
    return body


def _to_input_items(message: Message) -> list[JsonValue]:
    """One of our messages as OpenAI input items. An assistant message can be many."""
    if isinstance(message, UserMessage):
        return [{"type": "message", "role": "user", "content": message.content}]
    if isinstance(message, ToolResultMessage):
        return [
            {
                "type": "function_call_output",
                "call_id": message.tool_call_id,
                "output": message.content,
            }
        ]

    # Only our own provider_data can be sent back. Reasoning from another provider
    # is dropped, because OpenAI could not read it.
    ours = message.provider == PROVIDER_NAME
    content = list(message.content)
    # A reply that was cut off can end with reasoning. OpenAI expects what the reasoning
    # led to right after it, and could refuse the whole history without that.
    while content and isinstance(content[-1], ReasoningBlock):
        content.pop()
    items: list[JsonValue] = []
    for block in content:
        if isinstance(block, ReasoningBlock):
            if ours and block.provider_data is not None:
                items.append(block.provider_data)
        elif isinstance(block, TextBlock):
            item: dict[str, JsonValue] = {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": block.text}],
            }
            if ours and block.provider_data is not None:
                item.update(block.provider_data)
            items.append(item)
        else:
            items.append(
                {
                    "type": "function_call",
                    "call_id": block.id,
                    "name": block.name,
                    "arguments": json.dumps(block.arguments),
                }
            )
    return items


# 2. OpenAI's stream -> our events

# What OpenAI sends, as far as we use it. Pydantic checks it when it arrives and ignores
# the rest, so OpenAI can add to it.


class _Kind(BaseModel):
    """Read first, to know which model fits the rest."""

    type: str = ""


class _ItemEvent(BaseModel):
    item: dict[str, JsonValue]


class _DeltaEvent(BaseModel):
    delta: str


class _ArgumentsDeltaEvent(BaseModel):
    item_id: str
    delta: str


class _TextPart(BaseModel):
    text: str


class _RefusalPart(BaseModel):
    refusal: str


class _ReasoningItem(BaseModel):
    type: Literal["reasoning"]
    id: str
    summary: tuple[_TextPart, ...] = ()


class _MessageItem(BaseModel):
    type: Literal["message"]
    id: str
    content: tuple[dict[str, JsonValue], ...]
    phase: str | None = None
    """Newer models label messages with a phase, and want it sent back."""


class _FunctionCallItem(BaseModel):
    type: Literal["function_call"]
    id: str
    call_id: str
    name: str
    arguments: str


type _Item = _ReasoningItem | _MessageItem | _FunctionCallItem


class _InputDetails(BaseModel):
    cached_tokens: int | None = None


class _Usage(BaseModel):
    input_tokens: int
    input_tokens_details: _InputDetails | None = None
    output_tokens: int


class _IncompleteDetails(BaseModel):
    reason: str | None = None


class _Response(BaseModel):
    status: str | None = None
    incomplete_details: _IncompleteDetails | None = None
    usage: _Usage | None = None
    error: JsonValue = None


class _ResponseEvent(BaseModel):
    response: _Response


class _Error(BaseModel):
    """Accepts any values, because a strange error must still be shown."""

    code: JsonValue = None
    message: JsonValue = None


class _ErrorEvent(_Error):
    error: JsonValue = None


class StreamReader:
    """Reads OpenAI's stream events, one at a time, for one response.

    OpenAI sends each part of the response as an "output item": a reasoning item, a
    message or a function call. Each is announced, filled in piece by piece, and then
    sent again in full when it is done. We stream the pieces for live display, and
    build the final message only from the full items.
    """

    def __init__(self, model: str) -> None:
        self._model = model
        self._blocks: list[AssistantBlock] = []
        self._open: dict[str, BlockStarted] = {}
        """The event that opened each item still open, by OpenAI's item id."""
        self._call_ids: dict[str, str] = {}
        """Function calls have two ids. We use `call_id`; deltas only give `item_id`."""
        self._bad_call: ResponseFailed | None = None
        """Set if a call's arguments are not valid. That is only a failure if the reply
        was not cut off, which OpenAI says at the end."""
        self.finished = False

    def read(self, data: JsonValue) -> list[ProviderEvent]:
        """The events for one OpenAI stream event. Unknown events are ignored.

        Raises ValidationError if a known event does not look as it should.
        """
        match _Kind.model_validate(data).type:
            case "response.output_item.added":
                item = _read_item(_ItemEvent.model_validate(data).item)
                return self._start_item(item) if item else []
            case "response.reasoning_summary_text.delta":
                return [ReasoningDelta(text=_DeltaEvent.model_validate(data).delta)]
            case "response.output_text.delta":
                return [TextDelta(text=_DeltaEvent.model_validate(data).delta)]
            case "response.function_call_arguments.delta":
                piece = _ArgumentsDeltaEvent.model_validate(data)
                call_id = self._call_ids.get(piece.item_id)
                if call_id is None:
                    return []  # Never announced. The full item still comes.
                return [ToolCallWritingDelta(id=call_id, json_fragment=piece.delta)]
            case "response.output_item.done":
                raw_item = _ItemEvent.model_validate(data).item
                item = _read_item(raw_item)
                return self._finish_item(item, raw_item) if item else []
            case "response.completed" | "response.incomplete":
                response = _ResponseEvent.model_validate(data).response
                return self._finish_response(response)
            case "response.failed":
                response = _ResponseEvent.model_validate(data).response
                return self._fail(_failure_from_stream(_read_error(response.error)))
            case "error":
                event = _ErrorEvent.model_validate(data)
                error = _read_error(event.error) if event.error else event
                return self._fail(_failure_from_stream(error))
            case _:
                return []

    def close_open_blocks(self) -> list[ProviderEvent]:
        """Finish everything that started, from the inside out, for when the stream
        breaks off."""
        events: list[ProviderEvent] = [
            create_ending(started) for started in reversed(self._open.values())
        ]
        self._open.clear()
        return events

    def _start_item(self, item: _Item) -> list[ProviderEvent]:
        started: BlockStarted
        match item:
            case _ReasoningItem():
                started = ReasoningStarted()
            case _MessageItem():
                started = TextStarted()
            case _FunctionCallItem():
                self._call_ids[item.id] = item.call_id
                started = ToolCallWritingStarted(id=item.call_id, name=item.name)
        self._open[item.id] = started
        return [started]

    def _finish_item(
        self, item: _Item, raw_item: dict[str, JsonValue]
    ) -> list[ProviderEvent]:
        # Before closing the item, because this can raise. Then it is still open, and
        # `close_open_blocks` sends its ending.
        block = _create_block(item, raw_item)
        started = self._open.pop(item.id, None)
        ending: list[ProviderEvent] = [create_ending(started)] if started else []
        if not isinstance(block, ResponseFailed):
            self._blocks.append(block)
        elif isinstance(item, _FunctionCallItem):
            self._bad_call = block
        else:
            return ending + self._fail(block)
        return ending

    def _finish_response(self, response: _Response) -> list[ProviderEvent]:
        details = response.incomplete_details
        reason = details.reason if details else None
        cut_off = response.status == "incomplete" and reason == "max_output_tokens"
        if self._bad_call is not None and not cut_off:
            return self._fail(self._bad_call)

        self.finished = True
        events = self.close_open_blocks()
        message = AssistantMessage(
            provider=PROVIDER_NAME, model=self._model, content=tuple(self._blocks)
        )

        stop_reason: StopReason
        if cut_off:
            stop_reason = "max_tokens"
        elif response.status == "incomplete":
            return events + [
                _failure(
                    "refused",
                    f"OpenAI stopped the response early: {reason}.",
                    retryable=False,
                )
            ]
        else:
            stop_reason = "tool_calls" if message.tool_calls else "done"

        return events + [
            ResponseFinished(
                message=message,
                stop_reason=stop_reason,
                usage=_read_usage(response.usage),
            )
        ]

    def _fail(self, failure: ResponseFailed) -> list[ProviderEvent]:
        self.finished = True
        return self.close_open_blocks() + [failure]


def _read_item(item: dict[str, JsonValue]) -> _Item | None:
    """None for a kind we do not know. OpenAI may add some, and that must not break a
    reply."""
    match item.get("type"):
        case "reasoning":
            return _ReasoningItem.model_validate(item)
        case "message":
            return _MessageItem.model_validate(item)
        case "function_call":
            return _FunctionCallItem.model_validate(item)
        case _:
            return None


def _create_block(
    item: _Item, raw_item: dict[str, JsonValue]
) -> AssistantBlock | ResponseFailed:
    """One finished item as a part of our message, or why it is of no use.

    Raises ValidationError if its content does not look as it should.
    """
    match item:
        case _ReasoningItem():
            text = "\n\n".join(part.text for part in item.summary)
            # The whole item, encrypted reasoning included, goes back unchanged.
            return ReasoningBlock(text=text, provider_data=raw_item)
        case _MessageItem():
            refusals = [
                _RefusalPart.model_validate(part).refusal
                for part in item.content
                if part.get("type") == "refusal"
            ]
            if refusals:
                # Not an answer, so a script must be able to tell the difference.
                return _failure(
                    "refused",
                    f"OpenAI: the model refused. {' '.join(refusals)}",
                    retryable=False,
                )
            text = "".join(
                _TextPart.model_validate(part).text
                for part in item.content
                if part.get("type") == "output_text"
            )
            return TextBlock(
                text=text, provider_data={"phase": item.phase} if item.phase else None
            )
        case _FunctionCallItem():
            try:
                arguments = _load_json(item.arguments)
            except json.JSONDecodeError:
                arguments = None
            if not isinstance(arguments, dict):
                return _failure(
                    "unknown",
                    f"OpenAI: the {item.name} call's arguments are not a JSON object.",
                    retryable=True,
                )
            return ToolCallBlock(id=item.call_id, name=item.name, arguments=arguments)


def _read_usage(usage: _Usage | None) -> Usage | None:
    if usage is None:
        return None
    details = usage.input_tokens_details
    return Usage(
        input_tokens=usage.input_tokens,
        cached_input_tokens=details.cached_tokens if details else None,
        output_tokens=usage.output_tokens,
    )


async def _read_server_sent_events(
    response: httpx.Response,
) -> AsyncIterator[JsonValue]:
    """The JSON in each `data:` line of a stream of server-sent events.

    OpenAI puts each event on a single `data:` line, so the other lines, such as
    `event:` and the blank line between events, can be skipped.
    """
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            yield _load_json(line.removeprefix("data:"))


def _load_json(text: str) -> JsonValue:
    """Parse JSON, replacing halves of characters with "?".

    Models sometimes write only half of an emoji, such as `\\ud83d`. JSON allows it, but
    it is not valid text, so it could not be saved in a trace or sent again.
    """
    value = parse_json(text)
    if "\\ud" not in text.lower():
        return value
    return parse_json(json.dumps(value, ensure_ascii=False).encode(errors="replace"))


def _read_details(headers: Mapping[str, str]) -> _Details:
    """What the headers say about the request. The others, auth included, are left out.

    `x-request-id` is OpenAI's id for the request. `openai-processing-ms` is how long
    OpenAI says it worked on it.
    """
    request_id = headers.get("x-request-id")
    try:
        seconds = float(headers["openai-processing-ms"]) / 1000
    except (KeyError, ValueError):
        return _Details(request_id)
    return _Details(request_id, seconds)


# Errors

# OpenAI's error codes we know, and what they mean. The code is checked first, because
# it is more exact than the status: a 429 can be a rate limit or an empty account.
_KINDS_BY_CODE: dict[str, tuple[ErrorKind, bool]] = {
    "invalid_api_key": ("auth", False),
    "insufficient_quota": ("no_credit", False),
    "rate_limit_exceeded": ("rate_limit", True),
    "server_error": ("overloaded", True),
    "server_is_overloaded": ("overloaded", True),
    "context_length_exceeded": ("too_long", False),
}


def _classify(status: int | None, code: object) -> tuple[ErrorKind, bool]:
    """The kind of an error, and whether trying again could help.

    `status` is None for an error sent inside a stream, which only has a code.
    """
    if isinstance(code, str) and code in _KINDS_BY_CODE:
        return _KINDS_BY_CODE[code]
    if status in (401, 403):
        return "auth", False
    if status == 429:
        return "rate_limit", True
    if status is not None and (status in (408, 409) or status >= 500):
        return "overloaded", True
    if status == 400:
        return "bad_request", False
    return "unknown", False


def _failure_from_status(response: httpx.Response) -> ResponseFailed:
    """Explain a reply that was an error instead of a stream."""
    try:
        body = parse_json(response.content)
    except ValueError:
        body = None
    error = _read_error(body.get("error") if isinstance(body, dict) else None)
    message = error.message or response.text or "no details"
    kind, retryable = _classify(response.status_code, error.code)

    # OpenAI can say outright whether to retry. It knows better than our guess.
    should_retry: str | None = response.headers.get("x-should-retry")
    if should_retry in ("true", "false"):
        retryable = should_retry == "true"

    return ResponseFailed(
        error=ErrorInfo(
            kind=kind,
            message=f"OpenAI answered {response.status_code}: {message}",
            retryable=retryable,
            retry_after_seconds=_read_retry_after(response.headers),
        )
    )


def _read_error(error: JsonValue) -> _Error:
    """Read an error object. A proxy in between can send any JSON, such as the text
    "bad gateway", which is then the message."""
    if isinstance(error, dict):
        return _Error.model_validate(error)
    return _Error(message=error)


def _failure_from_stream(error: _Error) -> ResponseFailed:
    kind, retryable = _classify(None, error.code)
    message = f"OpenAI: {error.message or 'unknown error'}"
    return _failure(kind, message, retryable=retryable)


def _read_retry_after(headers: Mapping[str, str]) -> float | None:
    """How long OpenAI asked us to wait, from `retry-after-ms` or `retry-after`.

    `retry-after` is usually seconds, but the HTTP standard also allows a date.
    """
    try:
        return float(headers["retry-after-ms"]) / 1000
    except (KeyError, ValueError):
        pass
    value = headers.get("retry-after")
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):  # TypeError if the date has no time zone.
        return None


def _failure(kind: ErrorKind, message: str, *, retryable: bool) -> ResponseFailed:
    return ResponseFailed(
        error=ErrorInfo(kind=kind, message=message, retryable=retryable)
    )


_STOPPED_EARLY = _failure(
    "broken_stream",
    "OpenAI stopped sending before the response was complete.",
    retryable=True,
)

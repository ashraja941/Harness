"""JSON from outside, such as a reply or a file, with types that can be trusted.

`json.loads` returns `Any`, so nothing we do with the result is checked. Use
`parse_json`, and then a Pydantic model or `isinstance` to find out what is in it.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypedDict

from pydantic import JsonValue, ValidationError


def parse_json(text: str | bytes) -> JsonValue:
    """Raises ValueError if it is not JSON: JSONDecodeError, or UnicodeDecodeError for
    bytes that are not text."""
    value: JsonValue = json.loads(text)  # noqa: TID251 - the one place for it
    return value


@dataclass(frozen=True)
class Problem:
    """One thing that a Pydantic model did not accept."""

    name: str
    """Where it is, with dots, such as `retry.max_retries`."""
    message: str
    value: object


def find_problems(error: ValidationError) -> list[Problem]:
    details: Sequence[_ErrorDetails] = error.errors()
    return [
        Problem(
            name=".".join(str(part) for part in detail["loc"]),
            message=detail["msg"],
            value=detail["input"],
        )
        for detail in details
    ]


class _ErrorDetails(TypedDict):
    """The part of Pydantic's own type that we use, where `input` is `Any`."""

    loc: tuple[int | str, ...]
    msg: str
    input: object

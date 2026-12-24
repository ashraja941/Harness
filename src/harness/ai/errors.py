"""What went wrong with a request, in a form that belongs to no provider.

Each adapter turns its provider's errors into an ErrorInfo. Everything above the `ai`
layer reads only this: the loop to decide whether to retry, and a frontend to explain
the problem.
"""

from typing import Literal

from harness.ai.base import DataModel

type ErrorKind = Literal[
    "auth",
    "no_credit",
    "rate_limit",
    "overloaded",
    "network",
    "bad_request",
    "too_long",
    "refused",
    "broken_stream",
    "unknown",
]

_HINTS: dict[ErrorKind, str] = {
    "auth": "Check the API key: it is missing, wrong, or not allowed to use this "
    "model.",
    "no_credit": "The account has no credit left. Check its billing settings.",
    "rate_limit": "Too many requests for now. Wait a moment, then try again.",
    "overloaded": "The provider is having trouble. Try again in a moment.",
    "network": "Could not reach the provider. Check the connection, then try again.",
    "bad_request": "The provider rejected the request, which is probably a bug in the "
    "harness. The trace shows what was sent.",
    "too_long": "The conversation is too long for this model. Start a new one.",
    "refused": "The model refused, or its reply was blocked. Try other words.",
    "broken_stream": "The reply stopped before it was complete. Try again.",
    "unknown": "Something unexpected went wrong. The trace has the details.",
}


class InvalidKeyError(ValueError):
    """An API key that can never work, found before anything was sent. The message can
    be shown to the user: it does not contain the key."""


class ErrorInfo(DataModel):
    """Why a request failed, and whether trying again could help."""

    kind: ErrorKind
    message: str
    """What happened, in the words of the provider or library that reported it. Never
    contains the API key."""
    retryable: bool
    """True if sending the same request again could work, such as after a rate limit.
    False if it never will, such as with a bad API key."""
    retry_after_seconds: float | None = None
    """How long the provider asked us to wait before trying again, if it said."""

    @property
    def hint(self) -> str:
        """What a person could do about it."""
        return _HINTS[self.kind]

from typing import get_args

from harness.ai.errors import ErrorInfo, ErrorKind


def test_every_kind_of_error_has_a_hint() -> None:
    for kind in get_args(ErrorKind.__value__):
        assert ErrorInfo(kind=kind, message="", retryable=False).hint


def test_errors_survive_a_json_round_trip() -> None:
    error = ErrorInfo(
        kind="rate_limit", message="Slow down", retryable=True, retry_after_seconds=2.0
    )

    assert ErrorInfo.model_validate_json(error.model_dump_json()) == error

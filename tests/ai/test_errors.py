from typing import get_args

from harness.ai.errors import ErrorInfo, ErrorKind


def test_every_kind_of_error_has_a_hint() -> None:
    for kind in get_args(ErrorKind.__value__):
        assert ErrorInfo(kind=kind, message="", retryable=False).hint

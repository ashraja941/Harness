import pytest

import harness


def test_main_runs(capsys: pytest.CaptureFixture[str]) -> None:
    harness.main()

    assert "Harness" in capsys.readouterr().out

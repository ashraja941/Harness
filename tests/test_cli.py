from pathlib import Path

import pytest

from harness.cli import main


def test_demo_shows_a_complete_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "README.md").write_text("# My project 🎉\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    exit_code = main(["--demo"])

    lines = capsys.readouterr().out.splitlines()
    assert exit_code == 0
    assert lines[0] == "RunStarted"
    assert lines[-1].split(maxsplit=1) == ["RunFinished", "done, 2 turns"]
    # The model is scripted, but the tool really read the file.
    assert "    ToolFinished                # My project 🎉" in lines


def test_without_options_it_shows_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "--demo" in capsys.readouterr().out

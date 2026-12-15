import os
from pathlib import Path

import pytest

from harness.cli import _load_env_file, main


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


def test_a_prompt_needs_an_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert main(["hello"]) == 1
    assert "OPENAI_API_KEY" in capsys.readouterr().out


def test_env_file_sets_missing_variables_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# a comment\n\nHARNESS_A=from file\nHARNESS_B='quoted'\n", encoding="utf-8"
    )
    monkeypatch.setenv("HARNESS_A", "from shell")
    # Set, then removed, so that monkeypatch also removes it after the test.
    monkeypatch.setenv("HARNESS_B", "")
    monkeypatch.delenv("HARNESS_B")

    _load_env_file(env_file)

    assert os.environ["HARNESS_A"] == "from shell"
    assert os.environ["HARNESS_B"] == "quoted"

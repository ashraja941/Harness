import asyncio
import io
import os
import signal
import subprocess
import sys
import threading
from collections.abc import AsyncIterable, AsyncIterator
from pathlib import Path
from typing import override

import pytest

import harness.cli
import harness.coding.session
from harness.agent.events import AgentEvent, RunFinished, RunStarted
from harness.ai.errors import ErrorInfo
from harness.ai.events import ProviderEvent, ResponseFailed, TextStarted
from harness.ai.provider import ModelRequest
from harness.ai.providers.fake import FakeProvider
from harness.cli import main
from harness.coding.trace import TraceRecord, TraceRecorder
from harness.frontends.terminal import TerminalApp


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
    help_text = capsys.readouterr().out
    assert "--demo" in help_text
    assert "exit codes:" in help_text


def test_the_help_can_show_a_model_name_with_a_percent_sign(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text('{"model": "100%"}')

    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    assert "(now: 100%)" in capsys.readouterr().out


def test_the_help_works_with_a_bad_settings_file(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text("{")

    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    output = capsys.readouterr().out
    assert "not valid JSON" in output and "exit codes:" in output


def test_an_empty_prompt_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(harness.cli, "_run", lambda *args, **kwargs: 0)

    with pytest.raises(SystemExit) as stop:
        main([" "])

    assert stop.value.code == 2


def test_bytes_in_the_prompt_that_are_not_text_are_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        harness.cli, "_run", lambda session, prompt, *_, **__: prompts.append(prompt)
    )

    main(["caf\udce9"])  # How Python passes on a byte that it cannot decode.

    assert prompts == ["caf?"]


def test_a_reader_that_leaves_early_is_no_crash(tmp_path: Path) -> None:
    read_end, write_end = os.pipe()
    os.close(read_end)  # Like `harness --demo | head`, after head has left.

    done = subprocess.run(
        [sys.executable, "-c", "from harness.cli import main; exit(main(['--demo']))"],
        cwd=tmp_path,
        stdout=write_end,
        stderr=subprocess.PIPE,
        text=True,
    )
    os.close(write_end)

    assert (done.returncode, done.stderr) == (1, "")
    assert not (tmp_path / "traces").exists()


def test_ctrl_c_that_also_stops_the_reader_is_no_failure(tmp_path: Path) -> None:
    script = """
import signal
from harness import cli

print_events = cli.print_events

async def press_ctrl_c_and_print(events):
    signal.raise_signal(signal.SIGINT)
    return await print_events(events)

cli.print_events = press_ctrl_c_and_print
exit(cli.main(["--demo"]))
"""
    read_end, write_end = os.pipe()
    os.close(read_end)  # Like `harness ... 2>&1 | tee`, after tee has stopped.

    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        stdout=write_end,
        stderr=write_end,
    )
    os.close(write_end)

    assert done.returncode == 130
    assert len(saved_traces(tmp_path)) == 1


def test_a_prompt_needs_an_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    assert main(["hello"]) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().out


def saved_traces(folder: Path) -> list[list[TraceRecord]]:
    return [
        [
            TraceRecord.model_validate_json(line)
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        for path in sorted((folder / "traces").glob("*.jsonl"))
    ]


def test_trace_saves_every_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["--demo", "--trace"]) == 0

    [records] = saved_traces(tmp_path)
    *event_lines, last_line = capsys.readouterr().out.splitlines()
    # One record for each printed event, and then where the trace went.
    assert len(records) == len(event_lines)
    assert last_line.startswith("Trace saved to")


def test_two_traces_never_share_a_file(tmp_path: Path) -> None:
    for _ in range(3):
        harness.cli._save_trace(TraceRecorder(), tmp_path)

    assert len(saved_traces(tmp_path)) == 3


def test_a_trace_that_cannot_be_saved_does_not_hide_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "traces").touch()  # A file where the folder should be.
    monkeypatch.chdir(tmp_path)

    assert main(["--demo", "--trace"]) == 0
    assert "The trace could not be saved." in capsys.readouterr().out


def test_no_trace_without_asking_when_all_is_well(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["--demo"]) == 0

    assert not (tmp_path / "traces").exists()


def test_a_failed_run_saves_a_trace_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    failure = ResponseFailed(
        error=ErrorInfo(kind="auth", message="Bad key", retryable=False)
    )
    monkeypatch.setattr(
        harness.cli, "create_demo_provider", lambda: FakeProvider([failure])
    )

    assert main(["--demo"]) == 1

    [records] = saved_traces(tmp_path)
    assert records[-1].event.type == "run_finished"
    assert "Trace saved to" in capsys.readouterr().out


def test_a_crash_saves_a_trace_by_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def crashing_frontend(events: AsyncIterable[AgentEvent]) -> bool:
        async for _ in events:
            raise RuntimeError("frontend bug")
        return True

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(harness.cli, "print_events", crashing_frontend)

    with pytest.raises(RuntimeError, match="frontend bug"):
        main(["--demo"])

    # The frontend crashed on the first event, so that is all the trace has.
    [records] = saved_traces(tmp_path)
    assert [record.event for record in records] == [RunStarted()]


def test_a_bad_settings_file_stops_the_command(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text('{"max_turns": 0}')

    assert main(["--demo"]) == 2
    assert "max_turns: Input should be greater than or equal to 1, not 0" in (
        capsys.readouterr().out
    )


def test_unknown_settings_are_shown_and_the_command_still_runs(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text('{"colour": "blue"}')
    (tmp_path / "README.md").write_text("# Project\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert main(["--demo"]) == 0
    assert capsys.readouterr().out.startswith(
        f'{home / ".harness" / "settings.json"}: unknown setting "colour", ignored\n'
    )


def agent_options(
    home: Path, monkeypatch: pytest.MonkeyPatch, settings: str, flags: list[str]
) -> dict[str, object]:
    """Run the command with a settings file and flags, and return how the agent was
    made. Nothing is sent: the run itself is replaced."""
    (home / ".harness").mkdir()
    (home / ".harness" / "settings.json").write_text(settings)
    monkeypatch.chdir(home)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    made: dict[str, object] = {}

    def record_agent(**options: object) -> None:
        made.update(options)

    monkeypatch.setattr(harness.coding.session, "Agent", record_agent)
    monkeypatch.setattr(harness.cli, "_run", lambda *args, **kwargs: 0)
    assert main([*flags, "hello"]) == 0
    return made


def test_flags_win_over_the_settings_file(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = agent_options(
        home,
        monkeypatch,
        '{"model": "gpt-6.3-astra", "effort": "high", "max_turns": 7}',
        ["--model", "gpt-6-luna", "--effort", "low"],
    )

    assert (made["model"], made["effort"]) == ("gpt-6-luna", "low")
    assert made["max_turns"] == 7


def test_a_bad_flag_stops_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    assert main(["--model", "", "hello"]) == 2
    assert "model: String should have at least 1 character" in capsys.readouterr().out


def press_ctrl_c() -> None:
    if sys.platform == "win32":
        signal.raise_signal(signal.SIGINT)  # Here os.kill would end the program.
    else:
        os.kill(os.getpid(), signal.SIGINT)


class SilentProvider(FakeProvider):
    """Never answers, and presses Ctrl+C."""

    @override
    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        # From another thread and a little later, when the program only waits.
        threading.Timer(0.05, press_ctrl_c).start()
        await asyncio.wait_for(asyncio.Event().wait(), timeout=5)
        yield TextStarted()


def test_ctrl_c_cancels_the_run_even_if_it_cannot_say_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ClosedPipe(io.StringIO):
        @override
        def write(self, text: str) -> int:
            raise BrokenPipeError

        @override
        def fileno(self) -> int:
            return unread.fileno()

    unread = (tmp_path / "stderr").open("w")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(harness.cli, "create_demo_provider", lambda: SilentProvider([]))
    monkeypatch.setattr(sys, "stderr", ClosedPipe())

    with unread:
        assert main(["--demo"]) == 130


def test_ctrl_c_cancels_the_run_and_saves_a_complete_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(harness.cli, "create_demo_provider", lambda: SilentProvider([]))
    handler = signal.getsignal(signal.SIGINT)

    assert main(["--demo"]) == 130

    [records] = saved_traces(tmp_path)
    assert records[-1].event == RunFinished(reason="cancelled", turns=1)
    assert "Stopping." in capsys.readouterr().err
    assert signal.getsignal(signal.SIGINT) is handler


def test_a_second_ctrl_c_stops_at_once_and_saves_a_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def stuck_frontend(events: AsyncIterable[AgentEvent]) -> bool:
        async for _ in events:
            press_ctrl_c()
            press_ctrl_c()
            await asyncio.Event().wait()
        return True

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(harness.cli, "print_events", stuck_frontend)

    assert main(["--demo"]) == 130

    [records] = saved_traces(tmp_path)
    assert [record.event for record in records] == [RunStarted()]
    output = capsys.readouterr().out
    assert "Stopped." in output
    assert "Traceback" not in output


@pytest.mark.parametrize(
    ("app_code", "flags", "exit_code", "traces"),
    [(0, [], 0, 0), (0, ["--trace"], 0, 1), (1, [], 1, 1)],
    ids=["left", "left with a trace", "crashed"],
)
def test_without_a_prompt_a_conversation_opens(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_code: int,
    flags: list[str],
    exit_code: int,
    traces: int,
) -> None:
    def run_app(app: TerminalApp) -> None:
        app._session.trace.records.append(TraceRecord(seconds=0, event=RunStarted()))
        app._return_code = app_code

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(harness.cli, "_in_terminal", lambda: True)
    monkeypatch.setattr(TerminalApp, "run", run_app)

    assert main(flags) == exit_code
    assert len(list(tmp_path.glob("traces/*.jsonl"))) == traces


def test_leaving_without_a_question_saves_no_empty_trace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(harness.cli, "_in_terminal", lambda: True)
    monkeypatch.setattr(TerminalApp, "run", lambda app: None)

    assert main(["--trace"]) == 0
    assert not (tmp_path / "traces").exists()

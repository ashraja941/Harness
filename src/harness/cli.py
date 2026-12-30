"""The `harness` command."""

import argparse
import asyncio
import errno
import gc
import io
import os
import secrets
import signal
import sys
import threading
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import TextIO

from harness.agent.events import RunFinished
from harness.ai.errors import InvalidKeyError
from harness.coding.session import CodingSession, MissingKeyError
from harness.coding.settings import (
    Settings,
    SettingsError,
    apply_overrides,
    load_settings,
    user_settings_path,
)
from harness.coding.trace import TraceRecorder
from harness.demo import PROMPT, create_demo_provider
from harness.frontends.print_events import print_events

# Exit codes, following the usual Unix habits. Scripts only learn whether it worked;
# what went wrong is in the output and the trace.
EXIT_OK = 0
EXIT_NO_ANSWER = 1
EXIT_USAGE = 2  # also what argparse uses for a bad flag
EXIT_INTERRUPTED = 130  # 128 + SIGINT, what shells report after Ctrl+C

EXIT_CODES_HELP = f"""\
exit codes:
  {EXIT_OK}    the model gave a final answer, or you left the conversation
  {EXIT_NO_ANSWER}    no final answer: it failed, was cut off or hit the turn limit
  {EXIT_USAGE}    used wrongly, nothing was sent: bad flags, settings or API key
  {EXIT_INTERRUPTED}  stopped with Ctrl+C"""


EFFORTS = ("low", "medium", "high")


class Options(argparse.Namespace):
    """The flags, with the names that argparse gives them. Without this list they
    would have no types."""

    prompt: str | None = None
    demo: bool = False
    model: str | None = None
    effort: str | None = None
    trace: bool = False


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code, one of the EXIT_... values.

    For --help and bad flags, argparse exits by itself instead of returning.
    """
    _use_utf8_output()
    bad_settings = False
    try:
        settings, warnings = load_settings(user_settings_path())
    except SettingsError as error:
        # Go on until the flags are read, because --help should still work.
        print(error)
        bad_settings = True
        settings, warnings = Settings(), []
    for warning in warnings:
        print(warning)
    parser = argparse.ArgumentParser(
        prog="harness",
        description="A coding agent.",
        epilog=EXIT_CODES_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        help="ask one question and print every event; without it, a conversation opens",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="run a conversation written in advance and print every event",
    )
    parser.add_argument(
        "--model",
        # argparse fills in "%" codes, so a real "%" is written twice.
        help=f"OpenAI model (now: {settings.model})".replace("%", "%%"),
    )
    parser.add_argument(
        "--effort",
        choices=EFFORTS,
        help="how hard the model thinks "
        f"(now: {settings.effort or "the model's own default"})",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="save every event to traces/ (always done when a run fails)",
    )
    options = parser.parse_args(arguments, namespace=Options())
    if bad_settings:
        return EXIT_USAGE
    if options.prompt is not None and not options.prompt.strip():
        parser.error("the prompt is empty")
    # Flags win over the settings file. A flag that was not given is None.
    try:
        settings = apply_overrides(
            settings, {"model": options.model, "effort": options.effort}
        )
    except SettingsError as error:
        print(error)
        return EXIT_USAGE
    folder = Path.cwd()

    if options.demo:
        session = CodingSession(
            folder,
            settings=apply_overrides(settings, {"model": "scripted"}),
            provider=create_demo_provider(),
        )
        return _run(session, PROMPT, folder, trace=options.trace)
    if options.prompt is None and not _in_terminal():
        parser.print_help()
        return EXIT_OK

    try:
        session = CodingSession.create(folder, settings=settings)
    except MissingKeyError as error:
        print(error)
        return EXIT_USAGE
    except InvalidKeyError as error:
        print(f"{error} It comes from OPENAI_API_KEY.")
        return EXIT_USAGE
    if options.prompt is None:
        return _converse(session, folder, warnings, trace=options.trace)
    # Bytes that are not UTF-8 become "?", because they cannot be sent or saved.
    prompt = options.prompt.encode(errors="replace").decode()
    return _run(session, prompt, folder, trace=options.trace)


def _converse(
    session: CodingSession, folder: Path, warnings: Sequence[str], *, trace: bool
) -> int:
    """Open the full-screen app until the user leaves, and save a trace if needed.

    One trace covers the whole conversation. It is saved when asked for, when a run
    failed or when the app crashed. Not when a run was stopped, unlike after a single
    prompt: here that is a normal part of the conversation.
    """
    # Loading Textual is slow, so only do it when it is needed.
    from harness.frontends.terminal import TerminalApp

    # Python stops everything now and then to look for garbage among all objects. What
    # is loaded by now stays until the end, so leave it out: it makes the stops shorter.
    gc.freeze()

    app = TerminalApp(session, user_settings_path(), greeting=warnings)
    crashed = True
    try:
        app.run()
        # Textual shows a crash itself and reports it here, instead of raising it.
        crashed = bool(app.return_code)
    finally:
        if session.trace.records and (trace or crashed or session.trace.failed):
            _save_trace(session.trace, folder)
    return EXIT_NO_ANSWER if crashed else EXIT_OK


def _run(session: CodingSession, prompt: str, folder: Path, *, trace: bool) -> int:
    """Run one prompt, printing its events, and save a trace if one is needed.

    A trace is saved when asked for, when a run failed, when our own code crashed or
    when Ctrl+C stopped it, because those are the times one is needed to find out what
    happened.
    """
    crashed = True
    stopped = False
    ctrl_c = threading.Event()
    try:
        succeeded = asyncio.run(_print_run(session, prompt, ctrl_c))
        crashed = False
        last = session.trace.records[-1].event
        stopped = isinstance(last, RunFinished) and last.reason == "cancelled"
    except KeyboardInterrupt:
        # The second Ctrl+C. Asked for, so not shown as a crash.
        print("\nStopped.")
        return EXIT_INTERRUPTED
    except OSError as error:
        if not _reader_has_left(error):
            raise
        _discard(sys.stdout)
        crashed = False  # That is no crash.
        # Ctrl+C also stops the program that reads our output: `harness ... | tee`.
        stopped = ctrl_c.is_set()
        return EXIT_INTERRUPTED if stopped else EXIT_NO_ANSWER
    finally:
        if trace or crashed or stopped or session.trace.failed:
            _save_trace(session.trace, folder)
    if stopped:
        return EXIT_INTERRUPTED
    return EXIT_OK if succeeded else EXIT_NO_ANSWER


def _discard(output: TextIO) -> None:
    """Give output that nobody reads any more nowhere to go. Otherwise Python tries to
    write the rest once more when it exits, and a failure there changes our exit code.
    """
    os.dup2(os.open(os.devnull, os.O_WRONLY), output.fileno())


def _reader_has_left(error: OSError) -> bool:
    """Whether printing failed because nobody reads our output any more, as with `head`.

    Windows reports that as an invalid argument, and not as a broken pipe.
    """
    return isinstance(error, BrokenPipeError) or (
        sys.platform == "win32" and error.errno == errno.EINVAL
    )


async def _print_run(
    session: CodingSession, prompt: str, ctrl_c: threading.Event
) -> bool:
    """Print a run. The first Ctrl+C cancels it, and a second one stops the program.

    `ctrl_c` is set at the first one, because the run may not live to report it.
    """
    loop = asyncio.get_running_loop()
    usual_handler = signal.getsignal(signal.SIGINT)

    def cancel() -> None:
        session.cancel()
        # Not to the normal output, which Ctrl+C may have closed: `harness ... | tee`.
        # With `2>&1` this one is closed too.
        try:
            print("\nStopping. Ctrl+C again stops at once.", file=sys.stderr)
        except OSError:
            _discard(sys.stderr)

    def on_ctrl_c(number: int, frame: FrameType | None) -> None:
        signal.signal(signal.SIGINT, usual_handler)
        ctrl_c.set()
        # The loop may be asleep until the model answers, and this wakes it.
        loop.call_soon_threadsafe(cancel)

    signal.signal(signal.SIGINT, on_ctrl_c)
    try:
        return await print_events(session.run(prompt))
    finally:
        signal.signal(signal.SIGINT, usual_handler)


def _save_trace(recorder: TraceRecorder, folder: Path) -> None:
    # The time only has seconds. The random part keeps two runs in the same second from
    # sharing a file.
    name = f"{datetime.now():%Y-%m-%d_%H-%M-%S}_{secrets.token_hex(4)}.jsonl"
    path = folder / "traces" / name
    try:
        recorder.write(path)
    except OSError as error:
        print(f"The trace could not be saved. {error}")
        return
    print(f"Trace saved to {path}")


def _in_terminal() -> bool:
    """False if input or output is a file or a pipe, where no app can be shown."""
    streams: list[TextIO] = [sys.stdin, sys.stdout]
    return all(stream.isatty() for stream in streams)


def _use_utf8_output() -> None:
    """Windows may use an older encoding that fails on characters such as emoji."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

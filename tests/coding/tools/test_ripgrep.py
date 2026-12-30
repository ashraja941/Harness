import asyncio
from asyncio.subprocess import Process
from contextlib import aclosing
from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools import ripgrep
from harness.coding.tools.read import MAX_BYTES
from harness.coding.tools.ripgrep import Results, run_ripgrep
from harness.coding.tools.search import create_search_tool


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Process]:
    """Every program that a test starts."""
    processes: list[Process] = []
    create = asyncio.create_subprocess_exec

    async def create_and_remember(*args: object, **options: object) -> Process:
        process = await create(*args, **options)  # type: ignore[arg-type]  # only passed on
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create_and_remember)
    return processes


@pytest.fixture
def endless(tmp_path: Path) -> Path:
    """So many matches that ripgrep cannot finish unless someone reads them all."""
    path = tmp_path / "big.txt"
    path.write_bytes(b"match this line\n" * 500_000)
    return path


async def test_stops_ripgrep_when_nobody_reads_on(
    endless: Path, started: list[Process]
) -> None:
    problems: list[str] = []
    async with aclosing(run_ripgrep(endless, ["--regexp=match"], problems)) as lines:
        assert await anext(lines) == b"match this line"

    # It would be 0 if ripgrep had been allowed to finish.
    assert started[0].returncode not in (None, 0)
    assert problems == []


async def test_search_stops_ripgrep_at_the_maximum(
    endless: Path, started: list[Process]
) -> None:
    text = await create_search_tool(endless.parent).run({"pattern": "match"})

    assert "[Only the first" in text
    assert started[0].returncode not in (None, 0)


async def test_stops_ripgrep_after_a_cancel(
    endless: Path, started: list[Process]
) -> None:
    has_begun = asyncio.Event()

    async def search() -> None:
        async with aclosing(run_ripgrep(endless, ["--regexp=match"], [])) as lines:
            async for _ in lines:
                has_begun.set()
                await asyncio.sleep(0)

    task = asyncio.create_task(search())
    await has_begun.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert started[0].returncode not in (None, 0)


async def test_reports_a_line_that_is_too_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ripgrep, "LONGEST_OUTPUT", 1000)
    (tmp_path / "a.txt").write_bytes(b"match\n")
    (tmp_path / "b.txt").write_text("match" * 1000, encoding="utf-8")
    problems: list[str] = []

    output = run_ripgrep(tmp_path, ["--no-filename", "--regexp=match"], problems)
    async with aclosing(output) as lines:
        assert [line async for line in lines] == [b"match"]
    assert problems == ["Stopped at a line that is too long."]


async def test_ignores_the_users_own_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config"
    config.write_text("--invert-match\n", encoding="utf-8")
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(config))
    (tmp_path / "a.txt").write_text("yes\nno\n", encoding="utf-8")

    output = run_ripgrep(tmp_path / "a.txt", ["--regexp=yes"], [])
    async with aclosing(output) as lines:
        assert [line.strip() async for line in lines] == [b"yes"]


def test_results_stop_at_the_number_and_the_size() -> None:
    results = Results(2)
    assert [results.add(line) for line in ("a", "b")] == [True, True]
    assert results.to_text([], if_empty="") == "a\nb"
    assert not results.add("c")
    assert results.to_text([], if_empty="").startswith("a\nb\n\n[Only the first 2 ")

    results = Results(100)
    assert results.add("é" * (MAX_BYTES // 2 - 1))
    assert not results.add("é")


def test_a_problem_is_never_shown_as_no_results() -> None:
    results = Results(2)
    assert results.to_text([], if_empty="No matches.") == "No matches."
    with pytest.raises(ToolError, match="access denied"):
        results.to_text(["access denied"], if_empty="No matches.")

    results.add("a")
    text = results.to_text(["access denied", "access denied"], if_empty="No matches.")
    assert text == "a\n\n[Some results may be missing: access denied]"


async def test_a_pattern_that_no_program_can_be_given_is_refused(
    tmp_path: Path,
) -> None:
    for pattern in ("a\0b", "x" * 1_000_000):
        with pytest.raises(ToolError, match="too long, or has a zero byte"):
            await create_search_tool(tmp_path).run({"pattern": pattern})

    # Even if every character has to be escaped.
    (tmp_path / "a.txt").write_text('"' * 9_000)
    text = await create_search_tool(tmp_path).run({"pattern": '"' * 9_000})
    assert text.startswith("a.txt:1: ")

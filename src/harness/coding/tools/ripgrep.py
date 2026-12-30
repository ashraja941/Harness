"""Runs ripgrep (`rg`), the program that does the work for `search` and `find`.

It is fast and knows `.gitignore`, but not our rules. Check every path it returns with
`name_if_searchable` before the model sees it.
"""

import asyncio
import re
import sys
import sysconfig
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing, suppress
from pathlib import Path

from harness.agent.tools import ToolError
from harness.coding.tools.read import MAX_BYTES

# Installed with the harness, by the ripgrep-bin package. Its folder is often not in
# PATH, and another `rg` could be there instead.
RIPGREP = Path(sysconfig.get_path("scripts")) / (
    "rg.exe" if sys.platform == "win32" else "rg"
)

# The longest piece of output that we keep in memory, such as one line of a file.
LONGEST_OUTPUT = 10 * 1024 * 1024

# How many characters the options may have together. Windows allows about 32,000 for a
# whole command, and escaping can double them.
LONGEST_OPTIONS = 10_000


async def run_ripgrep(
    start: Path,
    options: Sequence[str],
    problems: list[str],
    *,
    files: str = "",
    end: bytes = b"\n",
) -> AsyncGenerator[bytes, None]:
    """Run ripgrep on a file or folder, and give its output piece by piece.

    `files` is a pattern that file names must match, relative to `start`. It can bring
    ignored files back, so compare the results with `list_files`. `end` is what ripgrep
    writes after each piece.

    What goes wrong is added to `problems`, because there may be good results as well.
    Use `aclosing`, so that ripgrep stops when you stop reading.
    """
    root = root_of(start)
    # Patterns are joined to their option with "=", so none can pass for an option.
    command = ["--no-config", "--hidden", "--sort=path", *options]
    if not _is_in_repository(root):
        # Without this, ripgrep only follows .gitignore in a git repository. Inside one,
        # this would make it follow the ones above the repository too.
        command.append("--no-require-git")
    if files:
        # ripgrep finds nothing for a pattern that starts with "./".
        command.append("--glob=" + re.sub(r"^(!?)(\./)+", r"\1", files))
    command.append("--glob=!.git")  # The last one wins, so `files` cannot undo it.

    options_text = "".join(command)
    if "\0" in options_text or len(options_text) > LONGEST_OPTIONS:
        raise ToolError("The pattern is too long, or has a zero byte in it.")

    process = await asyncio.create_subprocess_exec(
        RIPGREP,
        *command,
        "--",
        "." if start == root else f"./{start.name}",
        cwd=root,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=LONGEST_OUTPUT,
    )
    assert process.stdout is not None and process.stderr is not None
    # Read the errors at the same time: ripgrep waits if nobody does.
    errors = asyncio.create_task(process.stderr.read())
    try:
        while True:
            try:
                piece = await process.stdout.readuntil(end)
            except asyncio.IncompleteReadError:
                break  # The end of the output.
            except asyncio.LimitOverrunError:
                problems.append("Stopped at a line that is too long.")
                return
            yield piece.removesuffix(end)
        # 0 means that it found something, and 1 that it did not.
        if await process.wait() not in (0, 1):
            message = (await errors).decode(errors="replace").strip()
            problems.append(message[:1000] or "ripgrep failed.")
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):  # It may end by itself just before.
                process.kill()
        # What it wrote before it stopped must be read, or wait() may never return.
        await process.stdout.read()
        await process.wait()
        await errors


async def list_files(
    start: Path, problems: list[str], *, files: str = ""
) -> list[Path]:
    """Every file in `start`, sorted, without the ones that `.gitignore` leaves out."""
    found = await _list_files(start, problems, "")
    if not files:
        return found
    matching = set(await _list_files(start, problems, files))
    return [path for path in found if path in matching]


async def _list_files(start: Path, problems: list[str], files: str) -> list[Path]:
    root = root_of(start)
    options = ["--files", "--null"]
    output = run_ripgrep(start, options, problems, files=files, end=b"\0")
    async with aclosing(output) as names:
        return [root / name.decode(errors="replace") async for name in names]


def root_of(start: Path) -> Path:
    """The folder that ripgrep's paths are relative to."""
    return start if start.is_dir() else start.parent


def _is_in_repository(folder: Path) -> bool:
    return any((parent / ".git").exists() for parent in (folder, *folder.parents))


class Results:
    """The lines that a tool returns, up to a number of lines and MAX_BYTES."""

    def __init__(self, most: int) -> None:
        self._most = most
        self._lines: list[str] = []
        self._size = 0
        self._more = False

    def add(self, line: str) -> bool:
        """Add a line. False if there is no room for it, so the search can stop."""
        self._size += len(line.encode()) + 1
        self._more = len(self._lines) == self._most or self._size > MAX_BYTES
        if not self._more:
            self._lines.append(line)
        return not self._more

    def to_text(self, problems: Sequence[str], *, if_empty: str) -> str:
        """The text for the model. Raises ToolError if problems left us with nothing."""
        unique: dict[str, None] = dict.fromkeys(problems)  # Two runs can say the same.
        problem = "\n".join(unique)
        if problem and not self._lines:
            raise ToolError(f"Found nothing, but not everything went well: {problem}")
        notes = []
        if self._more:
            notes.append(
                f"[Only the first {len(self._lines)} results. There are more, so be "
                "more specific.]"
            )
        if problem:
            notes.append(f"[Some results may be missing: {problem}]")
        text = "\n".join(self._lines) or if_empty
        return text + "".join(f"\n\n{note}" for note in notes)

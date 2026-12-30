import asyncio
import codecs
import io
from pathlib import Path
from typing import BinaryIO

from pydantic import ConfigDict, Field

from harness.agent.tools import Tool, ToolError, create_tool
from harness.ai.base import DataModel
from harness.coding.tools.file_types import LONGEST_START, recognize
from harness.coding.tools.paths import find_allowed_path

# The most that one call returns, whichever comes first.
MAX_LINES = 2000
MAX_BYTES = 50 * 1024

# How much to show of a line that is longer than MAX_BYTES.
LONG_LINE_CHARACTERS = 2000

# UTF-16 has to be converted as a whole, so it must fit in memory.
MAX_UTF16_BYTES = 10 * 1024 * 1024

# With a larger part of unreadable characters than this, the rest is no use either.
MOST_UNREADABLE = 0.3


class ReadOptions(DataModel):
    """What the user can choose about `read`."""

    # The docstrings below become each field's description on the settings page.
    model_config = ConfigDict(use_attribute_docstrings=True)

    line_numbers: bool = False
    """Start each line that `read` returns with its number. This costs tokens."""

    show_total: bool = True
    """Say how many lines the file has when `read` returns only a part of it. When off,
    the rest of the file is not scanned."""


class ReadArguments(DataModel):
    path: str = Field(
        description="Path to the file, relative to the project folder",
    )
    offset: int = Field(default=1, ge=1, description="First line to return, from 1")
    limit: int = Field(default=MAX_LINES, ge=1, description="How many lines to return")


def create_read_tool(folder: Path, options: ReadOptions) -> Tool:
    """Create a tool that reads text files inside `folder`, and nowhere else."""
    folder = folder.resolve()
    description = (
        f"Read a text file in the project. Returns at most {MAX_LINES} lines or "
        f"{MAX_BYTES // 1024} KB. If there is more, the last line says how to continue."
    )
    if options.line_numbers:
        description += (
            " Each line starts with its number, such as `42: `, which is not part of "
            "the file."
        )

    async def read(arguments: ReadArguments) -> str:
        # Reading a file blocks, so do it in a thread and let other work continue.
        return await asyncio.to_thread(_read_text, folder, arguments, options)

    return create_tool(
        name="read",
        description=description,
        arguments=ReadArguments,
        run=read,
    )


def _read_text(folder: Path, arguments: ReadArguments, options: ReadOptions) -> str:
    requested = arguments.path
    path = find_allowed_path(folder, requested)
    try:
        if path.is_dir():
            raise ToolError(f"{requested} is a folder, not a file.")
        if not path.is_file():
            raise ToolError(f"{requested} does not exist.")
        with path.open("rb") as file:
            start = file.read(LONGEST_START)
            if kind := recognize(start):
                raise ToolError(f"{requested} is {kind}")
            file.seek(0)
            if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
                return _read_part(_utf16_to_utf8(file, requested), arguments, options)
            if b"\0" in start:  # Also when a later part is asked for.
                raise ToolError(f"{requested} is not a text file.")
            return _read_part(file, arguments, options)
    except OSError as error:
        raise ToolError(f"Could not read {requested}: {error.strerror}.") from error


def _utf16_to_utf8(file: BinaryIO, name: str) -> BinaryIO:
    """Convert a file that starts with the UTF-16 marker, as PowerShell 5 writes them.

    Not line by line: the byte of a line break also occurs inside other characters.
    """
    content = file.read(MAX_UTF16_BYTES + 1)
    if len(content) > MAX_UTF16_BYTES:
        raise ToolError(
            f"{name} is UTF-16 text, and too large to convert. The limit is "
            f"{MAX_UTF16_BYTES // 1024 // 1024} MB."
        )
    try:
        return io.BytesIO(content.decode("utf-16").encode())
    except UnicodeDecodeError as error:
        raise ToolError(
            f"{name} starts as UTF-16 text, but is damaged at byte {error.start}: "
            f"{error.reason}."
        ) from error


def _read_part(file: BinaryIO, arguments: ReadArguments, options: ReadOptions) -> str:
    """Return the lines that were asked for, and say how to continue if more follow.

    The rest of the file is counted at most, so even a huge file needs little memory.
    """
    first = arguments.offset
    for skipped in range(first - 1):
        if not _read_line(file):
            raise _past_the_end(arguments, skipped)

    lines, cut = _read_lines(file, min(arguments.limit, MAX_LINES))
    last = first + len(lines) - 1
    if not lines and first > 1:
        raise _past_the_end(arguments, last)

    notes = []
    content = b"".join(lines)
    try:
        # A cut line can end halfway a character. This decoder leaves that one out.
        text = codecs.getincrementaldecoder("utf-8")().decode(content, final=not cut)
    except UnicodeDecodeError:
        # Such as Windows-1252. Guessing the encoding could show wrong characters, and
        # nobody would notice.
        text = content.decode(errors="replace")
        if text.count("\ufffd") > MOST_UNREADABLE * len(text):
            raise ToolError(
                f"{arguments.path} is not a text file, or not in UTF-8 or UTF-16."
            ) from None
        notes.append(
            "[This file is not valid UTF-8. Each \ufffd is a character that could "
            "not be read.]"
        )
    if "\0" in text:
        raise ToolError(f"{arguments.path} is not a text file.")
    if first == 1:
        text = text.removeprefix("\ufeff")  # A marker that some Windows programs add.
    text = text.replace("\r\n", "\n")

    if cut:
        text = text[:LONG_LINE_CHARACTERS] + "\n"
        notes.append(
            f"[Line {first} is too long. Only its first {LONG_LINE_CHARACTERS} "
            "characters are shown.]"
        )
    if options.show_total:
        total = last + _count_lines(file)
        more = last < total
        shown = f"Lines {first}-{last} of {total}."
    else:
        more = bool(file.read(1))
        shown = f"Lines {first}-{last}, and there are more."
    if more:
        notes.append(f"[{shown} Continue with offset={last + 1}.]")
    if options.line_numbers:
        # StringIO only splits at "\n", as we do when counting. splitlines() does not.
        numbered = enumerate(io.StringIO(text), start=first)
        text = "".join(f"{number}: {line}" for number, line in numbered)
    if notes:
        text += "\n" + "\n".join(notes)
    return text or "(The file is empty.)"


def _past_the_end(arguments: ReadArguments, total: int) -> ToolError:
    return ToolError(
        f"{arguments.path} has no line {arguments.offset}. It has {total} in total."
    )


def _read_lines(file: BinaryIO, limit: int) -> tuple[list[bytes], bool]:
    """Read whole lines until a limit is reached, and leave the file after the last one.

    If the first line alone is over MAX_BYTES, return only the start of it, and True.
    """
    lines: list[bytes] = []
    size = 0
    while len(lines) < limit:
        start = file.tell()
        line = _read_line(file)
        if not line:
            break
        size += len(line)
        if size > MAX_BYTES:
            if not lines:
                return [line], True
            file.seek(start)
            break
        lines.append(line)
    return lines, False


def _read_line(file: BinaryIO) -> bytes:
    """Read one line, but keep only a little more than MAX_BYTES of it.

    Empty at the end of the file.
    """
    line = rest = file.readline(MAX_BYTES + 1)
    while rest and not rest.endswith(b"\n"):
        rest = file.readline(MAX_BYTES + 1)
    return line


def _count_lines(file: BinaryIO) -> int:
    """Count the lines from here to the end of the file."""
    count = 0
    block = b"\n"
    while next_block := file.read(1024 * 1024):
        block = next_block
        count += block.count(b"\n")
    # The last line may have no line break.
    return count if block.endswith(b"\n") else count + 1

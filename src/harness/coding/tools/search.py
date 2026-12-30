import base64
from contextlib import aclosing
from pathlib import Path

from pydantic import BaseModel, Field

from harness.agent.tools import Tool, create_tool
from harness.ai.base import DataModel
from harness.coding.tools.paths import find_searchable_path, name_if_searchable
from harness.coding.tools.ripgrep import Results, list_files, root_of, run_ripgrep

MAX_MATCHES = 100

# How much to show of a longer line, around the first match in it.
LINE_CHARACTERS = 500


class SearchArguments(DataModel):
    pattern: str = Field(min_length=1, description="Regular expression, for one line")
    path: str = Field(default=".", description="File or folder to search")
    files: str = Field(
        default="",
        description="Only search files that match, such as `*.py` or `api/**/*.ts`, "
        "relative to `path`",
    )


def create_search_tool(folder: Path) -> Tool:
    """Create a tool that finds text in the files inside `folder`."""
    folder = folder.resolve()

    async def search(arguments: SearchArguments) -> str:
        start = find_searchable_path(folder, arguments.path)
        root = root_of(start)
        problems: list[str] = []
        listed = None
        if arguments.files:
            listed = set(await list_files(start, problems))

        results = Results(MAX_MATCHES)
        names: dict[Path, str | None] = {}  # Checking a path takes time, so do it once.
        # Without --crlf, "$" would not match at the end of a line in a Windows file.
        options = ["--json", "--crlf", f"--regexp={arguments.pattern}"]
        output = run_ripgrep(start, options, problems, files=arguments.files)
        async with aclosing(output) as events:
            async for event in events:
                match = _read_match(event)
                if match is None:
                    continue
                found, number, line = match
                path = root / found
                if path not in names:
                    is_listed = listed is None or path in listed
                    names[path] = (
                        name_if_searchable(folder, path) if is_listed else None
                    )
                name = names[path]
                if name and not results.add(f"{name}:{number}: {line}"):
                    break
        return results.to_text(problems, if_empty="No matches.")

    return create_tool(
        name="search",
        description=(
            "Search the text of files in the project. Returns each matching line as "
            f"`path:line number: text`, at most {MAX_MATCHES}. Skips links, and "
            "files that `.gitignore` leaves out."
        ),
        arguments=SearchArguments,
        run=search,
    )


# What ripgrep writes with --json, as far as we use it.


class _Event(BaseModel):
    type: str


class _Text(BaseModel):
    """Either `text`, or `bytes` in base64 if it is not UTF-8."""

    text: str | None = None
    bytes: str = ""


class _Submatch(BaseModel):
    start: int


class _Match(BaseModel):
    path: _Text
    lines: _Text
    line_number: int
    submatches: tuple[_Submatch, ...]


class _MatchEvent(BaseModel):
    data: _Match


def _read_match(event: bytes) -> tuple[str, int, str] | None:
    """The path, line number and line, or None if this is not a match we can show."""
    # Read twice, because ripgrep's other events hold something else in `data`.
    if _Event.model_validate_json(event).type != "match":
        return None
    match = _MatchEvent.model_validate_json(event).data
    if match.path.text is None:
        return None  # The name is not valid text, so `read` could not open it either.

    if match.lines.text is not None:
        line = match.lines.text.encode()
    else:
        line = base64.b64decode(match.lines.bytes)
    if b"\0" in line:
        return None  # Not a text file.
    first = match.submatches[0].start if match.submatches else 0
    return match.path.text, match.line_number, _shorten(line.rstrip(b"\r\n"), first)


def _shorten(line: bytes, match_start: int) -> str:
    """Cut a long line, but keep the part around byte `match_start`."""
    text = line.decode(errors="replace")
    if len(text) <= LINE_CHARACTERS:
        return text
    match = len(line[:match_start].decode(errors="replace"))
    start = max(0, min(match - LINE_CHARACTERS // 2, len(text) - LINE_CHARACTERS))
    end = start + LINE_CHARACTERS
    before = "[cut]" if start > 0 else ""
    after = "[cut]" if end < len(text) else ""
    return before + text[start:end] + after

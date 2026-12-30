import asyncio
from pathlib import Path

from pydantic import Field

from harness.agent.tools import Tool, create_tool
from harness.ai.base import DataModel
from harness.coding.tools.paths import find_searchable_path, name_if_searchable
from harness.coding.tools.ripgrep import Results, list_files, root_of

MAX_FILES = 1000


class FindArguments(DataModel):
    pattern: str = Field(
        default="",
        description="Such as `*.py` or `api/**/*.ts`, relative to `path`. Leave it out "
        "to list what is directly in `path`",
    )
    path: str = Field(default=".", description="Folder to look in")


def create_find_tool(folder: Path) -> Tool:
    """Create a tool that finds files by name inside `folder`, or lists one folder."""
    folder = folder.resolve()

    async def find(arguments: FindArguments) -> str:
        start = find_searchable_path(folder, arguments.path)
        problems: list[str] = []
        found = await list_files(start, problems, files=arguments.pattern)
        if not arguments.pattern:
            found = _directly_in(root_of(start), found)
        # Checking many paths blocks, so do it in a thread and let other work continue.
        return await asyncio.to_thread(_show, folder, found, problems)

    return create_tool(
        name="find",
        description=(
            "Find files in the project by name, or list a folder. Returns at most "
            f"{MAX_FILES} paths. Skips links, and files that `.gitignore` leaves out."
        ),
        arguments=FindArguments,
        run=find,
    )


def _show(folder: Path, found: list[Path], problems: list[str]) -> str:
    results = Results(MAX_FILES)
    for path in found:
        name = name_if_searchable(folder, path)
        if name and not results.add(name + "/" if path.is_dir() else name):
            break
    return results.to_text(problems, if_empty="No files.")


def _directly_in(root: Path, files: list[Path]) -> list[Path]:
    """The files and folders directly in `root`. ripgrep itself never lists folders."""
    first_parts = (path.relative_to(root).parts[0] for path in files)
    names: dict[str, None] = dict.fromkeys(first_parts)
    return [root / name for name in names]

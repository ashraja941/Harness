"""The `read` tool."""

import asyncio
from pathlib import Path

from pydantic import Field

from harness.agent.tools import Tool, ToolError, create_tool
from harness.ai.base import DataModel

MAX_BYTES = 100_000


class ReadArguments(DataModel):
    path: str = Field(
        description="Path to the file, relative to the project folder",
    )


def create_read_tool(folder: Path) -> Tool:
    """Create a tool that reads text files inside `folder`, and nowhere else."""
    folder = folder.resolve()

    async def read(arguments: ReadArguments) -> str:
        # Reading a file blocks, so do it in a thread and let other work continue.
        return await asyncio.to_thread(_read_text, folder, arguments.path)

    return create_tool(
        name="read",
        description="Read a text file in the project. Returns the whole file.",
        arguments=ReadArguments,
        run=read,
    )


def _read_text(folder: Path, requested: str) -> str:
    path = _find_allowed_path(folder, requested)
    try:
        if path.is_dir():
            raise ToolError(f"{requested} is a folder, not a file.")
        if not path.is_file():
            raise ToolError(f"{requested} does not exist.")
        size = path.stat().st_size
        if size > MAX_BYTES:
            raise ToolError(
                f"{requested} is too big to read: {size:,} bytes. "
                f"The limit is {MAX_BYTES:,}."
            )
        # "utf-8-sig" also drops the invisible marker some Windows programs add.
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ToolError(f"{requested} is not a text file.") from error
    except OSError as error:
        raise ToolError(f"Could not read {requested}: {error.strerror}.") from error

    if "\0" in text:
        raise ToolError(f"{requested} is not a text file.")
    return text or "(The file is empty.)"


def _find_allowed_path(folder: Path, requested: str) -> Path:
    """Turn the model's path into a real one, or refuse it.

    Whatever a tool returns is sent to the model's provider, so this decides which
    files may leave the computer.
    """
    # resolve() follows ".." and links, so we check where the path really leads.
    path = (folder / requested).resolve()
    if not path.is_relative_to(folder):
        raise ToolError(f"{requested} is outside the project folder.")
    if _is_env_file(path):
        raise ToolError(f"{requested} may contain secrets, so it cannot be read.")
    return path


def _is_env_file(path: Path) -> bool:
    # On Windows, ".ENV", ".env." and ".env::$DATA" all open the same file as ".env".
    name = path.name.lower().split(":")[0].rstrip(". ")
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")

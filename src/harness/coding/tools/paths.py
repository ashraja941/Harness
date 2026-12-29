"""Which files the tools may open. Every tool that takes a path must ask here."""

from pathlib import Path

from harness.agent.tools import ToolError


def find_allowed_path(folder: Path, requested: str) -> Path:
    """Turn the model's path into a real one, or refuse it with a ToolError.

    Whatever a tool returns is sent to the model's provider, so this decides which
    files may leave the computer. `folder` must already be resolved.
    """
    # resolve() follows ".." and links, so we check where the path really leads.
    path = (folder / requested).resolve()
    if not path.is_relative_to(folder):
        raise ToolError(f"{requested} is outside the project folder.")
    if _is_env_file(path):
        raise ToolError(f"{requested} may contain secrets, so it cannot be read.")
    return path


def find_searchable_path(folder: Path, requested: str) -> Path:
    """The same, for tools that search: it must exist, and not be inside `.git`."""
    path = find_allowed_path(folder, requested)
    if ".git" in (part.lower() for part in path.relative_to(folder).parts):
        raise ToolError(f"{requested} is inside .git, which cannot be searched.")
    if not path.exists():
        raise ToolError(f"{requested} does not exist.")
    return path


def name_if_searchable(folder: Path, found: Path) -> str | None:
    """How to show a path that a search found, or None if the model may not see it.

    The name is relative to `folder` and has `/` on every system, so `read` accepts it.
    """
    try:
        path = find_searchable_path(folder, str(found))
    except ToolError:
        return None
    return path.relative_to(folder).as_posix()


def _is_env_file(path: Path) -> bool:
    # On Windows, ".ENV", ".env." and ".env::$DATA" all open the same file as ".env".
    name = path.name.lower().split(":")[0].rstrip(". ")
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")

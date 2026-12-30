"""Which files the tools may open. Every tool that takes a path must ask here."""

import os
from pathlib import Path

from harness.agent.tools import ToolError

SECRET_NAMES = {".envrc", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
SECRET_ENDINGS = (".env", ".pem", ".key")


def find_allowed_path(folder: Path, requested: str) -> Path:
    """Turn the model's path into a real one, or refuse it with a ToolError.

    Whatever a tool returns is sent to the model's provider, so this decides which
    files may leave the computer. `folder` must already be resolved.
    """
    # resolve() follows ".." and links, so we check where the path really leads.
    try:
        path = (folder / requested).resolve()
    except (OSError, RuntimeError, ValueError) as error:
        # Such as a link that leads to itself, or a zero byte in the name.
        raise ToolError(f"{requested!r} is not a usable path.") from error
    if not path.is_relative_to(folder):
        raise ToolError(f"{requested} is outside the project folder.")
    # Its config can hold a token, in the address that the project was cloned from.
    if ".git" in (part.lower() for part in path.relative_to(folder).parts):
        raise ToolError(f"{requested} is inside .git, which may contain secrets.")
    if _may_hold_secrets(path):
        raise ToolError(f"{requested} may contain secrets, so it cannot be read.")
    return path


def find_searchable_path(folder: Path, requested: str) -> Path:
    """The same, for tools that search: only a file or folder that exists.

    Nothing else, because ripgrep would wait forever for a pipe to say something.
    """
    path = find_allowed_path(folder, requested)
    # Unlike the methods of Path, these return False for a name that is too long.
    if not (os.path.isfile(path) or os.path.isdir(path)):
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


def _may_hold_secrets(path: Path) -> bool:
    """Judge a file by its name. This stops the usual ones, but no list is complete."""
    # On Windows, ".ENV", ".env." and ".env::$DATA" all open the same file as ".env".
    name = path.name.lower().split(":")[0].rstrip(". ")
    if name.startswith(".env."):
        return name != ".env.example"
    return name in SECRET_NAMES or name.endswith(SECRET_ENDINGS)

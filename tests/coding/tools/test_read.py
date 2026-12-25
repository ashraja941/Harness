import sys
from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools.read import MAX_BYTES, create_read_tool


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    (folder / "src").mkdir(parents=True)
    (folder / "README.md").write_text("# Harness\n", encoding="utf-8")
    (folder / "src" / "main.py").write_text("print('hé')\n", encoding="utf-8")
    (folder / ".env").write_text("KEY=secret", encoding="utf-8")
    (tmp_path / "private.txt").write_text("secret", encoding="utf-8")
    return folder


async def read(project: Path, path: str) -> str:
    return await create_read_tool(project).run({"path": path})


async def refusal(project: Path, path: str) -> str:
    with pytest.raises(ToolError) as error:
        await read(project, path)
    return str(error.value)


async def test_reads_files_in_the_project(project: Path) -> None:
    assert await read(project, "README.md") == "# Harness\n"
    assert await read(project, "src/main.py") == "print('hé')\n"
    assert await read(project, "src/../README.md") == "# Harness\n"
    assert await read(project, str(project / "README.md")) == "# Harness\n"


async def test_windows_files_look_the_same_as_others(project: Path) -> None:
    (project / "windows.txt").write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")

    assert await read(project, "windows.txt") == "one\ntwo\n"


async def test_says_when_a_file_is_empty(project: Path) -> None:
    (project / "empty.txt").touch()

    assert await read(project, "empty.txt") == "(The file is empty.)"


async def test_refuses_paths_outside_the_project(project: Path) -> None:
    outside = project.parent / "private.txt"

    for path in ("../private.txt", "src/../../private.txt", str(outside), ".."):
        assert "outside the project folder" in await refusal(project, path)


async def test_refuses_links_that_lead_outside_the_project(project: Path) -> None:
    link = project / "link"
    if sys.platform == "win32":
        # Normal Windows users may not create symlinks, but a junction works the same.
        import _winapi

        _winapi.CreateJunction(str(project.parent), str(link))
    else:
        link.symlink_to(project.parent)
    assert (link / "private.txt").exists()

    assert "outside the project folder" in await refusal(project, "link/private.txt")


async def test_refuses_env_files(project: Path) -> None:
    (project / ".env.local").write_text("KEY=secret", encoding="utf-8")
    (project / ".env.example").write_text("KEY=", encoding="utf-8")

    for path in (".env", "src/../.env", ".env.local", ".ENV", "src/.env"):
        assert "may contain secrets" in await refusal(project, path)
    assert await read(project, ".env.example") == "KEY="


@pytest.mark.skipif(sys.platform != "win32", reason="these names only work on Windows")
async def test_refuses_other_windows_names_for_env_files(project: Path) -> None:
    for path in (".env.", ".env ", ".env::$DATA", ".env:other"):
        assert "may contain secrets" in await refusal(project, path)


async def test_explains_files_it_cannot_read(project: Path) -> None:
    (project / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff")
    (project / "zeros.bin").write_bytes(b"\0\0\0")
    (project / "big.txt").write_text("a" * (MAX_BYTES + 1), encoding="utf-8")

    assert await refusal(project, "nope.txt") == "nope.txt does not exist."
    assert await refusal(project, "src") == "src is a folder, not a file."
    assert await refusal(project, "image.png") == "image.png is not a text file."
    assert await refusal(project, "zeros.bin") == "zeros.bin is not a text file."
    assert "too big to read: 100,001 bytes" in await refusal(project, "big.txt")

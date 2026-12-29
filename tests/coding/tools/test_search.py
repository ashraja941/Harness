from collections.abc import Callable
from pathlib import Path

import pytest

from harness.agent.tools import ToolError
from harness.coding.tools.search import (
    LINE_CHARACTERS,
    MAX_MATCHES,
    create_search_tool,
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    files = {
        "src/b.py": "import os\nKEY = 1\n",
        "src/a.py": "KEY = 2\n",
        "notes.md": "The KEY is here\n",
        ".github/ci.yml": "KEY: 3\n",
        ".gitignore": "build/\n*.log\n",
        "build/out.py": "KEY = 'ignored'\n",
        "src/debug.log": "KEY ignored\n",
        ".git/config": "KEY = git\n",
        ".env": "KEY=secret\n",
        "src/.ENV": "KEY=secret\n",
        ".env.local": "KEY=secret\n",
        ".env.example": "KEY=\n",
        "../private.txt": "KEY=secret\n",
    }
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


async def search(project: Path, pattern: str, **arguments: str) -> str:
    return await create_search_tool(project).run({"pattern": pattern, **arguments})


async def refusal(project: Path, pattern: str, **arguments: str) -> str:
    with pytest.raises(ToolError) as error:
        await search(project, pattern, **arguments)
    return str(error.value)


async def test_finds_lines_but_no_secret_or_ignored_ones(project: Path) -> None:
    assert await search(project, "KEY") == (
        ".env.example:1: KEY=\n"
        ".github/ci.yml:1: KEY: 3\n"
        "notes.md:1: The KEY is here\n"
        "src/a.py:1: KEY = 2\n"
        "src/b.py:2: KEY = 1"
    )
    assert await search(project, "nowhere") == "No matches."


async def test_can_search_one_folder_or_file(project: Path) -> None:
    both = "src/a.py:1: KEY = 2\nsrc/b.py:2: KEY = 1"

    assert await search(project, "KEY", path="src") == both
    assert await search(project, "KEY", path="src/a.py") == "src/a.py:1: KEY = 2"


async def test_can_search_some_files_only(project: Path) -> None:
    both = "src/a.py:1: KEY = 2\nsrc/b.py:2: KEY = 1"

    for files in ("*.py", "src/**", "./src/*.{py,js}"):
        assert await search(project, "KEY", files=files) == both
    assert await search(project, "KEY", path="src", files="a.*") == (
        "src/a.py:1: KEY = 2"
    )


async def test_a_filter_does_not_uncover_ignored_or_secret_files(project: Path) -> None:
    everything = await search(project, "KEY")

    for files in ("*", "**", "**/*"):
        assert await search(project, "KEY", files=files) == everything
    for files in ("*.log", "build/**", ".env", ".env.local", ".git/**"):
        assert await search(project, "KEY", files=files) == "No matches."


async def test_ignores_the_same_files_as_git(project: Path) -> None:
    everything = await search(project, "KEY")
    # Git does not look above the repository, for example in the user's home folder.
    above = project.parent / ".gitignore"
    above.write_text("*\n", encoding="utf-8")
    assert await search(project, "KEY") == everything
    assert "src/a.py" in await search(project, "KEY", path="src")
    above.unlink()

    # A folder that is not a repository can have a .gitignore too.
    (project / ".git").rename(project / "no longer git")
    assert "ignored" not in await search(project, "KEY")
    assert "ignored" not in await search(project, "KEY", path="src")


async def test_refuses_what_the_model_may_not_see(
    project: Path, link_folder: Callable[[Path, Path], None]
) -> None:
    link_folder(project / "link", project.parent)

    assert "outside the project" in await refusal(project, "KEY", path="..")
    assert "outside the project" in await refusal(project, "KEY", path="link")
    assert "may contain secrets" in await refusal(project, "KEY", path=".env")
    assert "inside .git" in await refusal(project, "KEY", path=".git")
    assert "does not exist" in await refusal(project, "KEY", path="missing")
    assert "secret" not in await search(project, "KEY")


async def test_a_bad_pattern_is_an_error(project: Path) -> None:
    assert "unclosed group" in await refusal(project, "KEY(")
    assert "unclosed" in await refusal(project, "KEY", files="{a")
    assert "Invalid arguments" in await refusal(project, "")


async def test_a_pattern_is_never_an_option(project: Path) -> None:
    (project / "options.txt").write_text("--files\n", encoding="utf-8")

    assert await search(project, "--files") == "options.txt:1: --files"
    assert await search(project, "KEY", files="--hidden") == "No matches."


async def test_shows_partial_results_when_something_failed(project: Path) -> None:
    (project / ".gitignore").write_text("*.log\n{a\n", encoding="utf-8")

    text = await search(project, "KEY", path="src")

    assert text.startswith("src/a.py:1: KEY = 2\nsrc/b.py:2: KEY = 1\n\n[Some results")


async def test_stops_at_the_maximum(project: Path) -> None:
    path = project / "many.txt"
    path.write_text("hit\n" * MAX_MATCHES, encoding="utf-8")
    assert "[" not in await search(project, "hit")

    path.write_text("hit\n" * (MAX_MATCHES + 1), encoding="utf-8")
    text = await search(project, "hit")
    assert text.count("many.txt") == MAX_MATCHES
    assert f"[Only the first {MAX_MATCHES} results." in text


async def test_cuts_a_long_line_around_the_match(project: Path) -> None:
    path = project / "long.txt"

    path.write_text("é" * 2000 + "hit" + "é" * 2000, encoding="utf-8")
    line = (await search(project, "hit")).removeprefix("long.txt:1: ")
    assert line.startswith("[cut]é") and line.endswith("é[cut]")
    assert "hit" in line
    assert len(line) == LINE_CHARACTERS + 2 * len("[cut]")

    path.write_text("hit" + "x" * 2000, encoding="utf-8")
    assert (await search(project, "hit")).startswith("long.txt:1: hitxx")
    path.write_text("x" * 2000 + "hit", encoding="utf-8")
    assert (await search(project, "hit")).endswith("xxhit")


async def test_reads_all_kinds_of_text(project: Path) -> None:
    (project / "windows.txt").write_bytes(b"one\r\ntwo\r\n")
    (project / "binary.dat").write_bytes(b"one\0two\n")
    (project / "latin.txt").write_bytes(b"caf\xe9 one\n")
    assert await search(project, "two") == "windows.txt:2: two"
    assert await search(project, "two", path="binary.dat") == "No matches."
    (project / "Ünï [x].txt").write_text("one\n", encoding="utf-8")

    assert await search(project, "one$") == (
        "latin.txt:1: caf\ufffd one\nwindows.txt:1: one\nÜnï [x].txt:1: one"
    )

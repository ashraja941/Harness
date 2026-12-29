"""Run every check: formatting, lint rules, types and tests.

    uv run python scripts/check.py

Claude Code also runs this with --hook each time it is about to stop, see
.claude/settings.json. Then it only runs if a file that is not a document changed since
the last time everything passed, and exit code 2 sends the errors back to Claude.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAST_PASSED = ROOT / ".cache" / "checks-passed"

# The quickest first, because we stop at the first one that fails.
CHECKS = [
    ["ruff", "format", "--check", "."],
    ["ruff", "check", "."],
    ["mypy"],
    ["pytest", "-q"],
]


def main() -> int:
    if "--hook" in sys.argv:
        # Not our own parse_json, so that this still works while our code is broken.
        event: dict[str, object] = json.load(sys.stdin)  # noqa: TID251
        return run_as_hook(event)
    before = fingerprint()  # Not after the checks: a file may change during them.
    for check in CHECKS:
        print(f"> {' '.join(check)}", flush=True)
        if subprocess.run([sys.executable, "-m", *check], cwd=ROOT).returncode:
            return 1
    remember(before)
    return 0


def run_as_hook(event: dict[str, object]) -> int:
    before = fingerprint()
    if LAST_PASSED.is_file() and LAST_PASSED.read_text() == before:
        return 0
    failure = find_failure()
    if failure is None:
        remember(before)
        return 0
    if event.get("stop_hook_active"):
        # Claude already had one chance to fix it. Tell the user instead of looping.
        answer: dict[str, str] = {"systemMessage": f"The checks still fail.\n{failure}"}
        print(json.dumps(answer))
        return 0
    print(f"Fix this before you finish, or say why not.\n{failure}", file=sys.stderr)
    return 2


def find_failure() -> str | None:
    """The output of the first check that fails, or None if all pass."""
    for check in CHECKS:
        done = subprocess.run(
            [sys.executable, "-m", *check],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )
        if done.returncode:
            return f"> {' '.join(check)}\n{done.stdout[-6000:]}"
    return None


def fingerprint() -> str:
    """Changes whenever a file that the checks look at changes."""
    # Every file that git does not ignore, because ruff checks the whole folder.
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        check=True,
    )
    digest = hashlib.sha256()
    for name in sorted(set(listed.stdout.decode().split("\0"))):
        file = ROOT / name
        if file.is_file() and file.suffix != ".md":  # Deleted files are listed too.
            digest.update(name.encode())
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def remember(passed: str) -> None:
    LAST_PASSED.parent.mkdir(exist_ok=True)
    LAST_PASSED.write_text(passed)


if __name__ == "__main__":
    sys.exit(main())

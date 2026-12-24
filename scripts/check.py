"""Run every check: formatting, lint rules, types and tests.

    uv run python scripts/check.py

Claude Code also runs this with --hook each time it is about to stop, see
.claude/settings.json. Then it only runs if Python files or settings changed since the
last time everything passed, and exit code 2 sends the errors back to Claude.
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
        return run_as_hook(json.load(sys.stdin))
    for check in CHECKS:
        print(f"> {' '.join(check)}", flush=True)
        if subprocess.run([sys.executable, "-m", *check], cwd=ROOT).returncode:
            return 1
    remember(fingerprint())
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
        print(json.dumps({"systemMessage": f"The checks still fail.\n{failure}"}))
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
    files = [ROOT / "pyproject.toml", ROOT / "uv.lock"]
    for folder in ("src", "tests", "scripts"):
        files += sorted((ROOT / folder).rglob("*.py"))
    digest = hashlib.sha256()
    for file in files:
        digest.update(str(file.relative_to(ROOT)).encode())
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()


def remember(passed: str) -> None:
    LAST_PASSED.parent.mkdir(exist_ok=True)
    LAST_PASSED.write_text(passed)


if __name__ == "__main__":
    sys.exit(main())

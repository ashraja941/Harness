"""The `harness` command. This is where all the layers are connected."""

import argparse
import asyncio
import io
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from harness.agent.agent import Agent
from harness.ai.openai import OpenAIProvider
from harness.coding.read import create_read_tool
from harness.demo import PROMPT, create_demo_provider
from harness.frontends.print_events import print_events

SYSTEM = "You are a coding agent."
DEFAULT_MODEL = "gpt-6-luna"


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code: 0 if it worked, 1 if it did not."""
    _use_utf8_output()
    parser = argparse.ArgumentParser(prog="harness", description="A coding agent.")
    parser.add_argument("prompt", nargs="?", help="what to ask the model")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="run a conversation written in advance and print every event",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"OpenAI model (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--effort",
        choices=["low", "medium", "high"],
        help="how hard the model thinks (default: the model's own default)",
    )
    options = parser.parse_args(arguments)
    folder = Path.cwd()

    if options.demo:
        return 0 if asyncio.run(_run_demo(folder)) else 1
    if options.prompt is None:
        parser.print_help()
        return 0

    _load_env_file(folder / ".env")
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        print("Set OPENAI_API_KEY, or put it in a .env file in this folder.")
        return 1
    agent = Agent(
        provider=OpenAIProvider(api_key),
        model=options.model,
        system=SYSTEM,
        tools=[create_read_tool(folder)],
        effort=options.effort,
    )
    return 0 if asyncio.run(print_events(agent.run(options.prompt))) else 1


async def _run_demo(folder: Path) -> bool:
    agent = Agent(
        provider=create_demo_provider(),
        model="scripted",
        system=SYSTEM,
        tools=[create_read_tool(folder)],
    )
    return await print_events(agent.run(PROMPT))


def _load_env_file(path: Path) -> None:
    """Copy `NAME=value` lines from a .env file into the environment.

    A variable that is already set wins, so the file never overrides the shell.
    Blank lines and lines starting with # are skipped.
    """
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def _use_utf8_output() -> None:
    """Windows may use an older encoding that fails on characters such as emoji."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

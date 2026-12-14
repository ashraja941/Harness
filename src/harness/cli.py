"""The `harness` command. This is where all the layers are connected."""

import argparse
import asyncio
import io
import sys
from collections.abc import Sequence
from pathlib import Path

from harness.agent.agent import Agent
from harness.coding.read import create_read_tool
from harness.demo import PROMPT, create_demo_provider
from harness.frontends.print_events import print_events


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command and return its exit code: 0 if it worked, 1 if it did not."""
    _use_utf8_output()
    parser = argparse.ArgumentParser(prog="harness", description="A coding agent.")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="run a conversation written in advance and print every event",
    )
    options = parser.parse_args(arguments)

    if not options.demo:
        parser.print_help()
        return 0
    return 0 if asyncio.run(_run_demo(Path.cwd())) else 1


async def _run_demo(folder: Path) -> bool:
    agent = Agent(
        provider=create_demo_provider(),
        model="scripted",
        system="You are a coding agent.",
        tools=[create_read_tool(folder)],
    )
    return await print_events(agent.run(PROMPT))


def _use_utf8_output() -> None:
    """Windows may use an older encoding that fails on characters such as emoji."""
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")

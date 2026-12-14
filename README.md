# Harness

A small coding agent, built in small steps so that every part of it can be
understood: what the model is sent, how tools run, how files are read, and what
happens when the context fills up.

It borrows ideas from other agents, mainly the three-layer design of
[Tau](https://github.com/huggingface/tau), but it is not a copy of any of them.

## Design

```text
frontends   print, interactive, later TUI or web    shows events, sends commands
   |  commands down                                 ^ events up
coding      file and shell tools, system prompt, sessions, config
agent       the loop, agent events, tool execution
ai          messages, tool specs, provider events, model adapters
```

- **Imports only point downward.** `ai` knows nothing about the loop, and `agent`
  knows nothing about files or the UI.
- **Events are the only way out, and commands the only way in.** Any frontend can
  use the same backend.
- **Events and commands are plain data** that can be turned into JSON, so the
  backend could later run as a separate server.

[docs/events.md](docs/events.md) shows a complete run, event by event.

## Status

It cannot talk to a real model yet. `uv run harness --demo` runs a scripted conversation
and prints every event. [docs/plan.md](docs/plan.md) has the direction, the milestones
and where we are.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```text
uv sync
uv run harness --demo
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mypy
```

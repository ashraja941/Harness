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

Nothing usable yet. The project has been reset and milestone 1 is next.

## Roadmap

1. **Model layer:** messages, provider events, a fake provider, OpenAI streaming,
   and a trace of every request and response.
2. **Agent loop:** tools, agent events, turn limits, errors.
3. **Coding tools:** `read`, `write`, `edit`, shell, and a print frontend. First
   usable agent.
4. **Context:** system prompt, `AGENTS.md`, token accounting.
5. **Interactive frontend:** commands, cancelling, tool approval.
6. **Sessions:** append-only JSONL history and resume.
7. **Compaction:** what to drop when the context fills up.
8. **Second provider and a richer frontend:** check that both boundaries hold.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```text
uv sync
uv run harness
uv run pytest
uv run ruff check .
uv run ruff format .
uv run mypy
```

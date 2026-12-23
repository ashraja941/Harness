# Harness

A small coding agent, built in small steps so that every part of it can be
understood: what the model is sent, how tools run, how files are read, and what
happens when the context fills up.

It borrows ideas from other agents, mainly the three-layer design of
[Tau](https://github.com/huggingface/tau), but it is not a copy of any of them.

## Design

```text
frontends   terminal app, print, later web          shows events, sends commands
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

`uv run harness` opens a conversation in the terminal, using OpenAI and a `read` tool,
with `OPENAI_API_KEY` in `.env`. Enter sends, Ctrl+J starts a new line, Escape stops the
agent and Ctrl+Q or `/exit` leaves. You can type while it works: what you send then waits
until it is done. `/settings` changes the settings. The conversation is not saved.

`uv run harness "What does README.md say?"` answers one question and prints every event.
`uv run harness --demo` runs a scripted conversation with no key. `--trace` saves every
event to `traces/`, and a trace is saved by itself when a run fails. It exits with 0
when the model gave a final answer or you left the conversation, 1 when it did not, 2 when it was used wrongly and
130 after Ctrl+C; `uv run harness --help` lists them.

[docs/plan.md](docs/plan.md) has the direction, the milestones and where we are.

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

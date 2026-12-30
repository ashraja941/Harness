# Harness

A coding agent built in small steps, so that every part of it can be understood: what the
model is sent, how tools run, how files are read, and what happens when the context fills
up. It is also meant to become an SDK for building agents, and to show everything that
happens inside one.

It borrows ideas from [Tau](https://github.com/huggingface/tau), Pi and opencode, but it
is not a copy of any of them.

## Design

```text
frontends   terminal app, print                     shows events, sends commands
   |  commands down                                 ^ events up
coding      CodingSession: file tools, settings, traces
agent       the loop, agent events, tool execution
ai          messages, tool specs, provider events, model adapters
```

- **Imports only point downward.** `ai` knows nothing about the loop, and `agent`
  knows nothing about files or the UI.
- **Events are the only way out, and commands the only way in.** Any frontend can
  use the same agent.
- **Events and commands are plain data** that can be turned into JSON, so the
  backend could later run as a separate server.

[docs/events.md](docs/events.md) shows a complete run, event by event.

## Using it

Put `OPENAI_API_KEY` in the environment or in a `.env` file. OpenAI is the only provider
for now, and the tools can only look: `read`, `find` and `search`.

- **`uv run harness`** opens a conversation. Enter sends, Ctrl+J starts a new line, Escape
  stops the agent, and Ctrl+Q or `/exit` leaves. Ctrl+C stops the agent too, and leaves
  when pressed twice. `/settings` changes the settings. The conversation is not saved.
  While the agent works, Enter adds your message before its next request, and Tab keeps it
  until the agent is done. Enter again, with nothing typed, sends it now: that stops the
  reply or tool that is going.
- **`uv run harness "What does README.md say?"`** answers one question and prints every
  event. Ctrl+C stops it properly, and pressing it again quits at once.
- **`uv run harness --demo`** runs a scripted conversation, with no key.
- **`--trace`** saves every event to `traces/`. This also happens when a run fails.

`uv run harness --help` lists the other flags and the exit codes.

[docs/plan.md](docs/plan.md) has the goal, the milestones and the decisions.

## Development

Requires [uv](https://docs.astral.sh/uv/).

```text
uv sync
uv run harness --demo
uv run python scripts/check.py    # formatting, lint rules, types and tests
uv run ruff format .              # fix the formatting
```

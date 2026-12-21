# Harness

A coding agent whose owner wants to understand every part of it. Clear, small code
matters more than features or speed of delivery. See `README.md` for the design.

Follow `docs/plan.md`. Before starting a milestone, compare how other agents do it and
settle its open questions with the owner. Update the plan when a milestone ends.

## Working rules

- Make one small change at a time, covering one idea.
- Say briefly what the change does, how other agents handle it, and why this choice
  was made. Do not quiz the owner.
- Leave the change uncommitted and stop. Commit only when the owner says so.
- The owner may edit, move or rewrite anything. Re-read files before continuing and
  build on their version.
- Ask the owner before every run against a real model, and say what will be sent.
  Real runs cost money and send data out. Tests, `--demo` and anything else that uses
  the fake provider need no approval.
- Add a dependency only in the commit that needs it.
- Name functions that build something `create_...`, not `make_...`.

## Architecture rules

- Layers, top to bottom: frontends, `coding`, `agent`, `ai`. Imports only point down.
- Frontends only receive events and send commands. They never reach into the loop.
- Events, commands and messages are Pydantic models that survive a JSON round trip.
- Every `...Started` event has a `...Finished` event, and it is always sent, even after
  a failure or a cancel. Single moments, such as deltas and `MessageAdded`, need no pair.
- A **run** is everything after one prompt. A **turn** is one model reply plus its tools.
  A **request** is only the model responding. `docs/events.md` shows the order; update it
  whenever the events change.
- Only provider adapters, in `ai/providers/`, know a provider's wire format.
- When adding a provider, record its prompt order and caching rules in
  `docs/context-notes.md`, with a link to the docs they came from.
- Never write API keys or auth headers to traces, logs or sessions.

## Ideas for later

The owner wants to think through how best to build what we send to the model. Until
the basic data flow works, do not optimize it. Add ideas to `docs/context-notes.md`.

## Checks

Run all of these before handing over a change:

```text
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

Tests use the fake provider. They must not need a network or an API key.

## Reference

Tau is cloned at `D:/opensource/tau`, checked out at an old commit. Read its finished
code with `git show main:<path>` and leave the checkout alone. Use it for ideas, not
for copying.

Pi, a minimal TypeScript coding agent, is cloned at `D:/opensource/pi-mono`, on its
`main` branch. The coding agent is in `packages/coding-agent`, the loop in
`packages/agent` and the providers in `packages/ai`. It is also for ideas, not for
copying.

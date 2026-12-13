# Harness

A coding agent whose owner wants to understand every part of it. Clear, small code
matters more than features or speed of delivery. See `README.md` for the design and
roadmap.

## Working rules

- Make one small change at a time, covering one idea.
- Say briefly what the change does, how other agents handle it, and why this choice
  was made. Do not quiz the owner.
- Leave the change uncommitted and stop. Commit only when the owner says so.
- The owner may edit, move or rewrite anything. Re-read files before continuing and
  build on their version.
- Add a dependency only in the commit that needs it.

## Architecture rules

- Layers, top to bottom: frontends, `coding`, `agent`, `ai`. Imports only point down.
- Frontends only receive events and send commands. They never reach into the loop.
- Events, commands and messages are Pydantic models that survive a JSON round trip.
- Only provider adapters know a provider's wire format.
- Never write API keys or auth headers to traces, logs or sessions.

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

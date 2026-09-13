# Harness

Harness is a learning rebuild of a Tau-style coding agent.

The goal is not to copy Tau line-for-line. The goal is to rebuild the same core ideas in small phases, using Tau's historical commits and current dev notes as references.

## Current State

Restarted from a clean implementation scaffold.

The next milestone is Phase 0: project foundation.

## Reference Commits

Use `D:/opensource/tau` as the reference repo. Checkout historical commits when studying each phase, then return to `main` when needed.

```text
35d6ca5 Phase 0 project foundation
963b9a0 Phase 1 core types and events
7a2a73f Phase 2 AI provider layer
be2056b Phase 3 pure agent loop
37b8822 Phase 4 agent harness
```

## Learning Roadmap

1. Phase 0: package scaffold, checks, placeholder command.
2. Phase 1: core JSON, message, tool, provider-event, and agent-event types.
3. Phase 2: provider protocol and deterministic fake provider.
4. Phase 3: pure agent loop with fake tools and tests.
5. Phase 4: reusable `AgentHarness` that owns transcript state.
6. Phase 5: coding tools such as `read`, `write`, `edit`, and `bash`.
7. Later: CLI rendering, sessions, project instructions, skills, context handling, and TUI.

## Workflow

For each phase:

1. Read the matching Tau dev note.
2. Checkout the matching Tau commit.
3. Inspect only the relevant files.
4. Implement the concept independently in this repo.
5. Add deterministic tests before moving on.

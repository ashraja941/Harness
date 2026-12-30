# Harness

A coding agent whose owner wants to understand every part of it. Clear, small code
matters more than features or speed of delivery. It will also become an agent SDK with
full observability, and both shape the code from now on.

- `docs/plan.md` has the goal, the order of the milestones and the decisions made.
- Linear, project "Harness", has what is left to do. Delete an issue when it is finished.
- Before starting a milestone, compare how other agents do it and settle its open
  questions with the owner.

## Working rules

- Make one small change at a time, covering one idea. Frontend code may come in bigger
  pieces, with the flow explained afterwards.
- Say briefly what the change does, how other agents handle it, and why this choice
  was made. Do not quiz the owner or turn the project into lessons.
- Leave the change uncommitted and stop. Commit only when the owner says so.
- The owner may edit, move or rewrite anything. Re-read files before continuing and
  build on their version.
- Ask the owner before every run against a real model, and say what will be sent.
  Real runs cost money and send data out. Tests, `--demo` and anything else that uses
  the fake provider need no approval.
- Add a dependency only in the commit that needs it.
- Name functions that build something `create_...`, not `make_...`.

## Workflow

For each issue:

1. **Plan.** Settle the open questions with the owner and write the answers in the issue.
   Suggest an EGM review (`/egm`) for public API, saved files, security, and anything
   that later issues build on. The owner approves the plan before any code.
2. **Build** one small change. A bug starts with a test that fails on the old code.
3. **Break it.** In a copy outside the repository, break the new behaviour in the ways
   that matter. A test must fail each time; if none does, add one. Tell the owner only
   when this found a problem: what was wrong, and what fixed it.
4. **Check, then hand over** uncommitted.

At the end of a milestone, before calling it finished:

- Suggest `/code-review` on everything since the last milestone.
- Run `/review-comments` on the same changes.
- Break the milestone's most important behaviour, as above.
- The owner decides what to fix now. The rest becomes Linear issues.

When the owner corrects the same thing twice, or a new area starts, suggest a check that
makes the mistake impossible: first a better design, then types, a lint rule, or a test.
Prefer a ruff rule or a short test over a new tool. Prove that it catches the mistake.

## Docs

- Give every fact one home: tasks and progress in Linear, how code works in the code,
  history in git, and direction and decisions in `docs/plan.md`.
- Do not write docs that go through the code file by file, or that track progress.
- When a change makes a sentence in a doc wrong, fix or remove it in the same change. When
  a decision changes, replace the old one.

## Comments

- A comment must tell the reader something useful that the code does not: what a function
  is for and how to use it, or a surprise they must know.
- Do not repeat what a name or a line already says.
- Do not excuse a problem. Fix it. If it has to wait, make a Linear issue and name it in
  the comment.

## Architecture rules

- Layers, top to bottom: frontends, `coding`, `agent`, `ai`. Imports only point down.
- Frontends only receive events and send commands. They never reach into the loop.
- Do not put anything in `cli.py` or a frontend that another application would need. It
  belongs in `coding`, behind `CodingSession`.
- Events only tell what happened. Only hooks may block or change something.
- Everything added to a request must have a source we can name, so its cost can be shown.
- Events, commands and messages are Pydantic models that survive a JSON round trip.
- Every `...Started` event has a `...Finished` event, and it is always sent, even after
  a failure or a cancel. Single moments, such as deltas and `MessageAdded`, need no pair.
- A **run** is everything from one prompt until the agent stops, including messages added
  on the way. A **turn** is one model reply plus its tools.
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

Run this before handing over a change. It checks formatting, lint rules, types and tests:

```text
uv run python scripts/check.py
```

In Claude Code, a hook also runs it before Claude finishes, if code changed.

Tests use the fake provider. They must not need a network or an API key.

## Reference

Tau is cloned at `D:/opensource/tau`, checked out at an old commit. Read its finished
code with `git show main:<path>` and leave the checkout alone. Use it for ideas, not
for copying.

Pi, a minimal TypeScript coding agent, is cloned at `D:/opensource/pi-mono`, on its
`main` branch. The coding agent is in `packages/coding-agent`, the loop in
`packages/agent` and the providers in `packages/ai`. It is also for ideas, not for
copying.

# Plan

Where this is going, and why it is built the way it is. What is left to do is in Linear,
how it works is in the code, and what was done is in the git history. So this page only
changes when the direction or a decision changes.

## Goal

A coding agent to use every day, like opencode or Claude Code, where every token and
every action can be explained. The owner drives it and learns from building it: how data
flows, what each tool does, and how the context is managed.

Two goals decide how the code is shaped, long before they are finished:

- **An agent SDK.** Our own applications are its first users.
- **Full observability.** We can always see what was sent, why, what it cost and what
  happened, first in files and later in dashboards.

A working agent comes first. Improving on how other harnesses work comes last, when we
can measure it.

## What follows from the two goals

```text
applications   cli.py, terminal app, later a Windows app, your scripts
                 |  commands                                    ^ events
coding         CodingSession: a coding agent for one folder     the SDK
agent          Agent: any agent, with your own tools            the SDK, lower level
ai             providers
```

- **Applications start and control an agent only through `CodingSession`.** If something
  in `cli.py` or the terminal app would be useful to a script, it belongs in `coding`.
- **Recording is not the application's job.** The session records what happens, so every
  application is covered.
- **Everything sent to the model has a known source,** such as the system prompt,
  `AGENTS.md`, a skill or a tool's result. That is how we can say what a skill costs.
  Providers only report totals, so the split is an estimate and is shown as one.
- **Watching and changing are separate.** Events only tell. Hooks can block or change.
- **Everything that crosses a layer is plain data,** so an application can run in another
  process or be written in another language.

## Milestones

The features of each one, and when it is done, are in Linear.

**A working agent**

3. **A conversation.** Explore a project together, without changing it.
4. **Changing things.** Write, edit and run commands, with approval and undo.
5. **Context.** Choose what the model sees, and show what fills it and what it costs.
6. **Sessions.** Save, continue and branch conversations.
7. **Compaction.** Go on when the context is full.
8. **Providers.** Other companies, local models, switching and spending limits.

**A powerful agent**

9. **Extending it.** Hooks, own tools, commands, skills and MCP.
10. **Bigger tasks.** Subagents, background work, planning, loops and the web.

**A platform**

11. **SDK.** A stable public API, also for programs in other languages.
12. **Observability.** A database of everything that happened, and tools to analyse it.
13. **Windows application.** The full application, with dashboards.
14. **Better harnesses.** Compare ideas with repeatable tests.

For each milestone: compare how others do it, settle the open questions, build it, then
use it together.

## Decisions

### Layers and commands

- **Commands are methods** on the session, such as `run` and `cancel`, and also exist as
  data. Nothing runs in the background. A command queue waits until a server needs one,
  and so does sending a command to the session as data.
- **A session always builds its own agent.** Applications pass in settings, a provider
  and extra tools, but never an `Agent`, so nothing that the session adds can be skipped.
- **`CodingSession.create` finds what is left out,** in the user's files and environment.
  The constructor only uses what it is given, for tests and for full control.
- **The key in `.env` is never copied into the environment,** because the commands that
  the agent runs would inherit it. Other lines in `.env` are ignored.
- **Messages sent during a run belong in the agent layer,** as in Tau and Pi, because only
  the loop knows when one can be added.
- **A test checks that imports only point down,** and that applications use only
  `CodingSession` and the plain data around it.

### Types

- **No `Any`, also not from a library.** It switches the checks off for everything it
  touches. JSON from outside goes through `parse_json` and then a Pydantic model, so a
  wrong shape is found where it enters. `pyproject.toml` has the rules. Tests may use a
  library's `Any`, but not write it.
- **An answer from OpenAI with a wrong shape fails the run** with what was wrong, but
  never the value, which could hold the key. Kinds of events we do not know are ignored.

### The loop

- **A failing tool does not stop the others.** Its error goes back to the model, which
  decides what to do.
- **Tools run one at a time,** in the order the model asked for them.
- **The turn limit is 50** unless the settings say otherwise. A follow-up is a new task, so
  the count starts again.
- **Steering messages go in all at once, follow-ups one at a time,** so that each task is
  finished before the next one. Pi takes one at a time for both.

### Tools

- **`read` returns at most 2,000 lines or 50 KB,** as in Pi, Tau and opencode, and says how
  to continue. It counts all the lines of the file, so the model knows how much is left.
- **Lenient when reading, strict when writing.** `read` converts UTF-16 with a marker, and
  shows other text with � for what it cannot read. It never guesses an encoding: a wrong
  guess looks right. Changing a file must keep its encoding, or be refused. Pi saves the �,
  and Claude Code did too until it refused such edits.
- **Line numbers and the total are settings,** `read.line_numbers` (off) and
  `read.show_total` (on), so that we can compare how well the agent works with each.
- **`find` and `search` stay when the shell arrives,** so that agents which may only read
  can explore without one. Pi gives its example planner the same tools. They keep secrets
  from the model only as long as it has no shell. Measure later if they are worth their
  tokens next to a shell.
- **They run ripgrep, from the `ripgrep-bin` package,** so it is installed with the
  harness and everyone has the same version. The package is not from ripgrep's author, so
  its version is fixed and only changed on purpose. Pi downloads ripgrep instead.
- **ripgrep searches, our code decides what the model sees.** Every path that comes back
  goes through the same check as in `read`.
- **Files that often hold secrets are refused by name,** such as `.env`, `.envrc`,
  `*.pem`, `*.key` and SSH keys. No list is complete, and a shell gets around it, so the
  shell needs approval of its own.

### Cancelling

- **A cancel is a flag** that the loop waits on together with its work. Cancelling the
  asyncio task could hit the frontend instead, and the closing events would be lost.
- **A cancelled reply keeps only its text,** so the user can refer back to it. Half a
  reasoning block or tool call cannot be sent back. Pi leaves the whole reply out; Tau
  keeps it.
- **Every tool call gets a result,** also when it was cancelled or never ran.
- **A cancelled run ends with a user message,** `[The user stopped this run.]`, so the
  model knows why the work stopped.
- **Sending a message now interrupts only the turn.** It stops the work as a cancel does,
  but the run goes on, and the model is told that it was interrupted, not stopped. A cancel
  always wins.

### Providers and errors

- **OpenAI's Responses API.** Newer models refuse tools with reasoning on Chat
  Completions.
- **The fake provider stays,** for tests and `--demo`.
- **The adapter advises, the loop decides.** The adapter says what went wrong, whether
  trying again could help and how long to wait. The loop retries and reports each try.
- **No retry once anything was streamed.** The run fails and the user decides.
- **A refusal is a failure,** not an empty answer, so a script can tell the difference.
- **Exit codes only say whether it worked,** as in Pi, Claude Code and Codex. The reason
  is in the output and the trace.

### Settings

- **One model describes every setting,** for the file, the flags and the settings page.
- **JSON in `~/.harness/`,** with only the settings that were changed. Flags win over it.
- **Never an API key.** Keys stay in the environment or `.env`.
- **Unknown keys give a warning, bad values stop the command.**
- **Changes apply from the next conversation.**

### Terminal app

- **During a run, Enter steers and Tab sends a follow-up.** Tau and Pi use Alt+Enter for
  the second, but that is full screen in Windows Terminal.
- **Enter on the empty box sends the waiting steering now.** It needs no extra key, but a
  double Enter by accident can stop a tool.
- **Textual,** because typing while the agent works was a must. Tau uses it too; Pi wrote
  its own library.
- **It keeps no conversation.** The agent does, and the app draws its events.
- **Only the newest three screens have widgets.** The rest is plain data, and scrolling
  up builds it again. With every widget kept, a long conversation froze the app for up to
  0.7s. Tau does the same.

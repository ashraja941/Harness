# Plan

A rough direction, not a contract. We change it when we learn something.

## Goal

A coding agent we would actually use, where the owner can explain every part: what the
model is sent, how tools run, how files are read and changed, and what happens when the
context fills up.

## How each milestone goes

1. **Compare.** Look at how Tau and other agents solve it, and what is good or bad there.
2. **Decide.** Settle the open questions listed under the milestone.
3. **Build.** Small changes, each reviewed before it is committed.
4. **Run it.** Use the result together and check it against "Done when".
5. **Update this page** before starting the next one.

## Where we are

**Finished:** the types, milestone 1 and milestone 2. `uv run harness "question"` asks
OpenAI, uses `read`, retries what can be retried, and saves a trace when asked or when
something fails. `uv run harness --demo` does the same with a scripted model.

**Now:** milestone 3, a conversation. The agent can be cancelled, and the terminal
frontend with its settings page is built. Next are the tools to list and search files,
and better reading.

Each milestone builds the basic version first and checks it against "Done when". Extras
come after that, in their own small changes.

## Milestones

### 1. Skeleton

The whole data flow from prompt to answer, with a fake model.

- The agent loop
- Something that owns the history between runs
- A basic `read` tool
- A frontend that prints every event

**Decided:**

- A failing tool does not stop the others. Its error goes back to the model as the
  tool's result, and the model decides what to do.
- Tools run one at a time, in the order the model asked for them.
- The turn limit is 50 by default. Reaching it ends the run with `turn_limit`.
- A test checks that imports only point down the layers.

**Done when:** one command runs a scripted conversation and prints the sequence shown in
`docs/events.md`. ✅

### 2. A real model

Swap the fake for OpenAI without changing anything above it. All the new code lives in
one adapter in `ai`, plus a few lines in `cli.py` to choose it.

**Basic version, in this order:**

1. **Build the request.** A function that turns a `ModelRequest` into the JSON OpenAI
   expects. No network: tests compare its output with JSON we write by hand.
2. **Read the stream.** A function that turns OpenAI's stream events into our
   `ProviderEvent`s. Tests feed it a stream recorded once from the real API, saved in
   `tests/`, so they never need a key.
3. **Send it.** The provider class: post the request with `httpx` and pass each line of
   the reply to step 2. Expected problems, such as a bad key or a lost connection,
   become `ResponseFailed`.
4. **Settings.** The API key comes only from `OPENAI_API_KEY`. The model and effort
   are flags with defaults.
5. **Ask a question.** `uv run harness "question"` sends one prompt to the real model
   with the `read` tool and prints the events. `--demo` keeps working.

At this point we check the first half of "Done when": it answers a question about this
repo using `read`.

**Then, one at a time:**

6. **Traces.** Save the agent events of a conversation, each with its time, to one
   JSON Lines file in `traces/`, which git ignores. Written with `--trace`, and always
   when a run fails or crashes. Never the key or headers. In this order:
   1. A trace recorder that watches events and writes them.
   2. OpenAI's request id and server time on `RequestFinished`, read by the adapter
      from those two headers only.
   3. `--trace`, writing on failure, and `traces/` in `.gitignore`.
   4. A test that a whole traced conversation never contains the key.
   5. A real run, read together line by line.
7. **Errors, retries and settings.** Every failure is data, so any frontend, headless
   included, can show it or act on it. In this order:
   1. `ErrorInfo`: a kind, such as `auth` or `rate_limit`, a message, whether trying
      again could help, and how long to wait. It replaces the error strings in events.
   2. The OpenAI adapter maps its status codes, error codes and `retry-after` to it.
   3. A `Settings` model with every setting, its default, limits and description.
   4. Loading `~/.harness/settings.json`, with clear errors for bad values.
   5. Retries in the loop, with a `RetryWaiting` event, using the settings.
   6. Exit codes: whether it worked, not why. `0` answered, `1` no answer, `2` used
      wrongly (nothing sent), `130` Ctrl+C. Pi, Claude Code and Codex also keep them
      coarse; scripts that need the reason will read `--json` output later.
   7. With milestone 3: a settings page that edits and saves the same file.

**Status:** steps 1 to 6 work against the real API. In step 7, errors (7.1 and 7.2)
and settings (7.3 and 7.4, with flags on top) are done. Retries (7.5) work in the loop,
tested with the fake provider, and exit codes (7.6) are done. The settings page (7.7)
and saving came with the terminal frontend in milestone 3.

#### Settings, in detail

**Goal:** one description of every setting, used by the file, the flags and a future
settings page, so they can never disagree.

**Where the code goes**

- `coding/settings.py` holds the `Settings` model, loading and saving. `coding` is
  where the application is put together, so it owns the user's choices.
- The lower layers never read settings. They receive plain values: the loop gets a
  `RetryPolicy` model from `agent`, the provider gets a model name and effort.
- `cli.py` loads the settings, applies flags on top, and hands the values down. The
  settings page in milestone 3 will call the same load and save functions.

**The model**

- A Pydantic model. Each field has a default, limits (such as `max_retries` from 0 to
  10) and a `description`. The settings page can build its form from the model's JSON
  schema: names, descriptions, limits and choices, with no second list to maintain.
- First settings:
  - `model`: `gpt-6-luna`
  - `effort`: `low`, `medium`, `high`, or none for the model's own default
  - `max_turns`: 50
  - `retry.max_retries`: 2
  - `retry.first_wait_seconds`: 1, doubled for each attempt, with some randomness
  - `retry.longest_wait_seconds`: 30, also the most we accept from `retry-after`
- Never the API key. It stays in the environment or `.env`, so the settings file is
  safe to show, copy or share.

**The file**

- `~/.harness/settings.json`. Missing means all defaults; it is not created until
  something is saved.
- Only the settings you changed are written, so a new default reaches you unless you
  chose otherwise.
- Saving writes a temporary file and then renames it, so a crash cannot leave half a
  file.
- Later, `.harness/settings.json` in a project, for settings that belong to one repo.

**Order, later wins:** defaults, user file, project file (later), flags. Environment
variables only for the API key, for now.

**Errors:** a bad file stops the command before any run, with a message that names
the file, the setting, the value and what is allowed, such as
`settings.json: retry.max_retries must be at most 10, not 50`. It never falls back
to defaults without saying so.

**Steps, one change each**

1. `RetryPolicy` in `agent`, and the `Settings` model in `coding`, with tests that the
   defaults match what `cli.py` uses today. `cli.py` uses it instead of its constants.
2. Loading the user file, with errors that name the setting. Tests use a temporary
   folder, never the real home folder.
3. Flags on top of the file, so `--model` and `--effort` still win.
4. Saving, so the settings page has something to call. Tested by saving, loading and
   comparing.

**Decided:** no `harness settings` command. `/settings` in the conversation shows where
the file is and what each value is set to.

**Decided:**

- The Responses API. Newer models refuse tools with reasoning on Chat Completions.
- `gpt-6-luna` is the default model: OpenAI's cheapest, at $0.10 in and $0.50 out per
  million tokens. `--model` picks another, such as `gpt-6.3-astra`.
- Settings are flags, plus `OPENAI_API_KEY` from the environment or a `.env` file in
  the current folder. The shell wins over the file.
- The fake provider stays, for tests and `--demo`.
- The adapter advises: it says what kind of error it was, whether retrying could help,
  and how long the provider asked us to wait. The loop decides, retries and reports
  each attempt, so the trace shows every one.
- 2 retries by default. Waits grow, and the provider's `retry-after` wins.
- No retry once anything has been streamed. The run fails and the user decides.
- Settings are JSON in `~/.harness/`, later also per project. The API key never goes
  there.
- Unknown keys in the settings file, such as a typo or a setting from a newer version,
  are ignored with a warning that names them. An older version still starts, and a
  typo does not go unnoticed. Bad values still stop the command.

**Done when:** it answers a question about this repo using `read`, and we can open the
trace and explain every part of it. ✅

**What the real run showed** (2026-12-20, `gpt-6-luna`, two turns, about $0.00013):

- The first request waited 1.57s for its first event, but OpenAI says it worked for
  only 0.37s. The rest is connecting and queueing. The second request reused the
  connection, and its gap was about 0.13s.
- Nothing was cached: OpenAI only caches prompts of 1,024 tokens or more, and ours was
  595. Milestone 5 will need longer conversations to show caching.
- With no effort set, the model sent no reasoning at all, not even an empty block.
- Nothing failed, so retries are still only tested with the fake provider.
- 106 of the 126 trace records were deltas.

### 3. A conversation

Talk to it, and let it explore but not change anything.

- Commands from the frontend: prompt and cancel
- An interactive terminal frontend
- Tools to list and search files, with the same folder and `.env` rules as `read`
- Better reading. Today `read` returns a whole text file or refuses it:
  - **Part of a file:** let the model choose where to start and how many lines it wants,
    and tell it how much is left. Today, files over 100 KB are refused.
  - **Types of file:** today, anything that is not UTF-8 text gets the same "not a text
    file" error. Recognize common types, such as images, PDFs and notebooks, then decide
    for each one whether to read it, convert it, or explain why not. Also decide what to
    do with text in other encodings, such as UTF-16.

**Decide:** How much does `read` return when the model does not say? Which types of file
are worth supporting?

**Decided:**

- **Commands are methods.** The frontend reads `agent.run(...)` and calls
  `agent.cancel()`, or `agent.send(Cancel())`. Nothing runs in the background. A command
  queue waits until several frontends or a server need it.
- **A cancel is a flag** that the loop waits on together with its work. Cancelling the
  asyncio task could hit the frontend instead, and the closing events would be lost.
- **A cancelled reply keeps only its text,** so the user can refer back to it. Half a
  reasoning block or tool call cannot be sent back. Pi leaves the whole reply out; Tau
  keeps it.
- **Every tool call gets a result:** the real one, "Cancelled by the user." or "Not run:
  cancelled by the user."
- **The frontend is a full-screen app made with Textual.** Typing while the agent works
  was a must. Tau uses Textual too; Pi wrote its own library. The app keeps no
  conversation: the agent does, and the app draws its events.
- **Only the newest part of a conversation has widgets,** about three screens. The rest
  is plain data, and scrolling up builds it again. Every widget slows down each redraw
  and Python's garbage collector: with all of them kept, 150 answers froze the app for
  up to 0.7s, and now 200 answers stay below 0.1s. Tau does the same.
- **A message sent during a run waits in the frontend** until that run is done. After a
  cancel or a failure it goes back to the box, because it was written for a run that did
  not go as planned. Letting the agent see it during the run is steering, for later.
- **Changed settings apply from the next conversation.**
- **A cancelled run ends with a user message,** `[The user stopped this run.]`, so the
  model knows why the work stopped.

**Done when:** we can ask several questions in a row about a repo we do not know, and
stop it halfway without breaking anything.

### 4. Changing things

The first version that is useful for real work.

- Asking the user for approval
- `write` and `edit`
- A shell tool with live output and a time limit
- `.env` files: `read` refuses them for now. Let the user approve it instead, and make
  sure the shell tool cannot be used to get around it

**Decide:** What needs approval, and what can be remembered? How does `edit` find the
place to change? Which shell do we use on Windows?

**Done when:** it fixes a small bug in this repo, and nothing changed without approval.

### 5. Context

Decide carefully what the model sees. The questions are in `docs/context-notes.md`.

- The system prompt
- Project instructions from `AGENTS.md`
- Notes from the harness, such as a changed git branch
- A view of what fills the context, what it costs, and how much was cached

**Decide:** The checklist in the context notes.

**Done when:** we can say what every part of the context is for, and show with numbers
that caching works.

### 6. Sessions

- Save each conversation to a file as it happens
- Resume one

**Decide:** What has to be saved so that a resumed request is exactly the same?

**Done when:** we can close it halfway through a task and continue later.

### 7. Compaction

- Notice when the context is nearly full
- Replace old messages with a summary

**Decide:** What must never be lost? When is it worth losing the cache?

**Done when:** a task too long for one context still finishes.

### 8. Prove the design

- A second provider
- A second frontend

**Done when:** both work without changes to the agent layer.

## Maybe later

Not planned, so they should not shape the code yet: running tools in parallel, images,
subagents, MCP, skills, a sandbox, and running the backend as a server.

- **An application log.** One running log for the whole app, using Python's `logging`,
  with JSON lines so it can be sent elsewhere. Warnings and errors by default, more
  with `--verbose`. A trace shows what one conversation did; the log shows what the
  application went through.
- **Raw stream lines in traces,** as an option for checking how we use an API.
- **`harness trace <file>`,** which prints a trace as a readable timeline.
- **When the reply's headers arrived,** on `RequestFinished`, to split the wait before
  the first event into connecting and queueing on one side and the model on the other.
  In the first real run, 1.2s of a 1.57s wait could not be explained.
- **Steering and follow-ups:** talking to the agent while it works, without cancelling.
  The loop would add the message after the current turn's tools, or when the run would
  end.
- **`--json`,** which prints every event as JSON Lines instead of text, so a script can
  read why a run failed. Events are already JSON, so it costs little. Pi's JSON mode
  does the same (`packages/coding-agent/docs/json.md`).

# A tour of the code

A guide for reading Harness from the bottom up: why it is split the way it is, what
each file does, and what to look at closely in each one. It describes the code as of
milestone 2, with errors done and settings next.

## The idea in one picture

```text
              you
               │ prompt                      ▲ events, printed
┌──────────────▼─────────────────────────────┴──────────────┐
│ frontends   print_events.py, trace.py                      │  shows what happened
├────────────────────────────────────────────────────────────┤
│ coding      read.py                                        │  what a coding agent needs
├────────────────────────────────────────────────────────────┤
│ agent       agent.py, loop.py, tools.py, events.py         │  the loop
├────────────────────────────────────────────────────────────┤
│ ai          messages, events, errors, provider             │  talking to a model
│             providers/  fake, openai                       │
└────────────────────────────────────────────────────────────┘
   cli.py and demo.py sit outside the layers and connect them.
```

There are three backend layers, `ai`, `agent` and `coding`, and frontends on top.

**Each layer only knows the ones below it.** `ai` does not know there is a loop.
`agent` does not know it is a *coding* agent, or that there is a screen. A test,
`tests/test_layers.py`, reads every import and fails if one points up.

**Information flows two ways, in two different forms:**

- **Down, as calls.** `cli.py` calls `agent.run(prompt)`. The loop calls
  `provider.stream(request)`. Each layer asks the one below it for something.
- **Up, as events.** The provider yields `ProviderEvent`s, the loop passes them on and
  adds its own `AgentEvent`s, and the frontend receives all of them. Nothing below a
  frontend ever prints, asks the user anything, or decides how something looks.

**Everything that moves between layers is plain data.** Messages, events, errors and
requests are Pydantic models that survive a JSON round trip. That is what makes traces
possible today, and it is what would let the backend run as a separate server later.

### Why three layers, and why these three

Each layer answers one question, and changes for one reason:

| Layer | Question it answers | Changes when... |
|---|---|---|
| `ai` | How do we talk to a model? | a provider changes its API, or we add a provider |
| `agent` | How does an agent work? | we change how turns, tools or retries work |
| `coding` | What makes it a *coding* agent? | we add a tool, change the prompt, add sessions |
| frontends | How does a person see it? | we change what is shown, or add a new screen |

Splitting it this way means a new provider touches one file in `ai`, a new tool one
file in `coding`, and a new screen one file in `frontends`, without the others knowing.
Tau, which this borrows the idea from, uses the same three layers.

### Three words that are easy to mix up

- **A run** is everything after one prompt, until the agent stops.
- **A turn** is one model reply, plus the tools it asked for. A run has many turns.
- **A request** is only the part where the model is responding. A turn usually has
  one request, and one more for each time a failed request is retried.

`docs/events.md` shows a whole run, event by event. Read it next to this page.

---

## The `ai` layer: talking to a model

Everything here is about one model response. It knows nothing about loops, tools
running or files. Read the files in this order.

### `ai/base.py` (13 lines)

`DataModel`, the base of every message, event and error.

**Pay attention to** the two settings on it. `extra="forbid"` makes a typo in a field
name an error instead of being silently ignored. `frozen=True` means nothing can be
changed after it is made, which is why the history can only grow and never be edited
by accident. To "change" one, code makes a copy with `model_copy(update=...)`, which
you will see in the OpenAI adapter.

### `ai/messages.py` (105 lines)

The conversation, in a form that belongs to no provider: `UserMessage`,
`AssistantMessage` and `ToolResultMessage`. An assistant message is a list of blocks:
`TextBlock`, `ToolCallBlock` and `ReasoningBlock`.

**Pay attention to:**

- **The list of messages is the model's whole memory.** A model remembers nothing
  between requests; we send all of it every time. This file is therefore the shape of
  what the model knows.
- **`provider_data`** on each block. It holds whatever the provider needs back,
  untouched, such as OpenAI's encrypted reasoning. Only the adapter that wrote it reads
  it, which is why `AssistantMessage` records `provider` and `model`.
- **`ToolResultMessage.is_error`.** The model only reads `content`, so errors must be
  explained there in words. `is_error` is for our own code.

### `ai/tools.py` (18 lines)

`ToolSpec`: a tool's name, description and JSON schema, as the model sees it.

**Pay attention to** what is *not* here: the code that runs the tool. The model only
ever sees the description, so the description is really part of the prompt. Running
tools belongs to `agent`.

### `ai/events.py` (189 lines)

`ProviderEvent`: what a provider reports while a response streams in. The docstring at
the top shows the whole sequence.

**Pay attention to:**

- **Deltas are for display only.** `TextDelta`, `ReasoningDelta` and
  `ToolCallWritingDelta` let a screen show the reply as it is written. The real content
  comes from the complete message in `ResponseFinished`.
- **"Writing a tool call" is not running it.** `ToolCallWriting...` is the model
  producing the request. Nothing runs until the whole response has finished, because
  it can still fail.
- **Every stream ends with exactly one `ResponseFinished` or `ResponseFailed`.** Both
  carry `request_id` and `processing_seconds` when the provider sent them.
- **`create_ending`** at the bottom is the only place that pairs each `...Started`
  with its `...Finished`. Code that has to close things after a failure uses it.
- **`ResponseOutcome = ResponseFinished | ResponseFailed`** is a plain assignment, not
  a `type` statement, so that `isinstance` can use it. The comment says why.

### `ai/errors.py` (57 lines)

`ErrorInfo`: why a request failed, as data. A `kind` (`auth`, `rate_limit`,
`too_long` and so on), a `message`, whether trying again could help, and how long the
provider asked us to wait.

**Pay attention to** the split of work. The adapter decides the kind and whether a retry
could help, because only it understands the provider's codes. Everything above reads
only `ErrorInfo`. The `hint` is a property looked up from the kind, so it is not stored
in traces.

### `ai/provider.py` (41 lines)

`ModelRequest` (everything sent for one response) and `Provider`, the interface every
provider has: a single method, `stream(request)`.

**Pay attention to:**

- **`Provider` is a `Protocol`.** A class counts as a provider if it has a matching
  `stream` method; it does not have to inherit anything. That is why `FakeProvider`
  and `OpenAIProvider` share no base class.
- **The promise in the docstring:** expected problems, like a bad key, are reported as
  `ResponseFailed`. An exception means a bug. The loop relies on this, and has a safety
  net for when a provider breaks it.

### `ai/providers/`

One file per provider: the adapters that implement `Provider`. Everything else in `ai`
is shared by all of them. Adding a provider means adding a file here and choosing it in
`cli.py`.

### `ai/providers/fake.py` (87 lines)

`FakeProvider`: replays prepared responses instead of calling a model. Every test and
`--demo` use it, so nothing needs a network or a key.

**Pay attention to** `requests`, the list of every request it received. Tests use it to
check exactly what the model would have been sent. That is how we test what goes into
the context without paying for a model.

### `ai/providers/openai.py` (487 lines)

The only file that knows OpenAI's format. It is the largest file, but it is three
separate jobs plus error handling, in this order:

1. **`create_request_body`** turns a `ModelRequest` into the JSON for
   `POST /v1/responses`. `_to_input_items` converts each message. Note
   `store: false` (OpenAI keeps nothing, we send everything each time) and
   `include: ["reasoning.encrypted_content"]` (so reasoning comes back to us to resend).
2. **`StreamReader`** turns OpenAI's stream into our events, one OpenAI event at a time.
   OpenAI announces each part of the reply as an "output item", streams it, then sends
   it again in full. Deltas become our delta events; the final message is built only
   from the full items. `_open` remembers which items are still open, so they can be
   closed if the stream breaks.
3. **`OpenAIProvider.stream`** sends the request with `httpx`, feeds each line to the
   reader, and turns every problem into `ResponseFailed`. Every way out goes through
   `_complete`, which adds the request id and hides the API key in any error text.

**Pay attention to:**

- **Where the API key goes.** It is put in one header in `stream` and removed from
  error text in `_complete`. Nothing else touches it. `tests/test_secrets.py` proves a
  trace never contains it.
- **`_read_details`**: the only two headers we keep. Everything else is left behind.
- **`_classify`**: OpenAI's error codes are checked before the HTTP status, because a
  code is more exact (a 429 can be a rate limit or an empty account).
- **Two ids for one tool call.** OpenAI's item `id` and its `call_id`. We use `call_id`;
  `_call_ids` maps one to the other because deltas only carry the item id.
- **Reasoning is sent back unchanged.** `_finish_item` keeps the whole reasoning item in
  `provider_data`, and `_to_input_items` sends it back, but only for messages that came
  from OpenAI.

---

## The `agent` layer: the loop

This turns "ask a model once" into "keep going until the job is done". It knows about
tools in general but not about any particular tool, files, or screens.

### `agent/events.py` (148 lines)

`AgentEvent`: everything a frontend can see. The run, turn and request events are
added here; the streaming events from `ai` are included as they are. `RetryWaiting`
sits between a failed request and the next try, and says which retry it is and how
long the wait is.

**Pay attention to** the two rules in the docstring. Every `...Started` has a
`...Finished`, even after a failure ("Finished" means it stopped, not that it worked).
And collecting every `MessageAdded` gives exactly the history. These two rules are what
let a frontend, a trace, or a future session file rebuild everything from events alone.

### `agent/tools.py` (73 lines)

`Tool` (a `ToolSpec` plus the function that runs it), `ToolError`, and `create_tool`.

**Pay attention to `create_tool`.** One Pydantic class describes a tool's arguments and
is used twice: to make the JSON schema the model sees, and to check what the model
actually sent. `run` only ever receives arguments that passed. A model's mistake
becomes a `ToolError` whose message tells the model what to fix. `_SchemaWithoutTitles`
removes words from the schema that the model would pay for and not need.

### `agent/loop.py` (279 lines)

The heart of the agent. `run_loop` does one run; `_take_turn` does one turn;
`_ask_model` sends one request, again if it may; `_run_tool` runs one tool;
`_stream_safely` protects the loop from a broken provider.

**Pay attention to:**

- **The shape of `run_loop`.** It sends `TurnStarted`, passes on everything from
  `_take_turn`, and always sends `TurnFinished`. If `_take_turn` decided the run should
  stop, its last event is the `RunFinished` to send, which `run_loop` holds back until
  the turn is closed. That is how every way out of a turn closes it.
- **The four ways a turn ends**, numbered in `_take_turn`: the request failed; the reply
  was cut off (tool calls get "not run" results, because providers reject a call with
  no result); no tools were asked for (the final answer); or tools ran and the loop
  goes round again.
- **`messages`** grows only from `MessageAdded` events, the same rule the `Agent` uses.
  The loop never changes the history passed in.
- **`_run_tool` never raises.** A missing tool, a `ToolError`, or a crash all become a
  result the model reads. A failing tool does not stop the run; the model decides.
- **`_ask_model` retries.** A failed request is sent again only if the error is
  retryable, retries are left (`retry_wait` in `agent/retry.py` decides, and how long
  to wait), and nothing was streamed yet. Each attempt has its own `RequestStarted`
  and `RequestFinished`, with `RetryWaiting` between them. The retry count is a local
  variable, so each request starts with its full set. The wait is a `sleep` passed in,
  so tests never really wait.
- **`_stream_safely`** guarantees, whatever the provider does, that everything it
  started is finished and the last event is a `ResponseFinished` or `ResponseFailed`.

### `agent/agent.py` (76 lines)

`Agent`: one conversation. It keeps the history between runs and the settings for
each one, and refuses to start a second run while one is going.

**Pay attention to** how the history is kept: each `MessageAdded` is appended *before*
the event is passed on, so the history is never behind what a frontend has seen. And
the docstring of `run`: the work only moves forward as events are read. Nothing happens
in the background.

---

## The `coding` layer: what makes it a coding agent

Today this layer is small: one tool. It will grow the most, with more tools, the system
prompt, project instructions, settings and sessions.

### `coding/read.py` (79 lines)

The `read` tool: returns a whole text file inside the project folder.

**Pay attention to `_find_allowed_path`.** Whatever a tool returns is sent to the
model's provider, so this function decides which files can leave your computer. It
follows `..` and links before checking the path is inside the folder, and refuses
`.env` files, including the Windows spellings that open the same file (`.ENV`,
`.env.`, `.env::$DATA`). Also note that reading runs in a thread, so a slow disk does
not freeze the loop.

---

## Frontends: showing what happened

Frontends receive events and nothing else. They never reach into the loop.

### `frontends/print_events.py` (127 lines)

Prints every event as an indented line. After a failed run, it prints the error in full
with its hint.

**Pay attention to** how indentation works: go in after any name ending in `Started`,
come back out at one ending in `Finished`. It needs no list of events, only the pairing
rule. A single moment such as `RetryWaiting` matches neither, so it is printed at the
level it happens without changing the indent. And `_shorten`, which removes control characters, because text from a file or a
model could contain codes that change how your terminal behaves.

### `frontends/trace.py` (62 lines)

`TraceRecorder`: passes events through unchanged and keeps each one with the seconds
since the start, then writes them as JSON Lines.

**Pay attention to** `watch`: it is a frontend that sits between the agent and another
frontend, adding nothing to the stream. Records are kept in memory, so a trace can
still be written after a failure even if nobody asked for one.

---

## Outside the layers: putting it together

### `cli.py` (164 lines)

The `harness` command: reads the flags, loads `.env`, builds an `Agent` with a provider
and tools, and passes its events through the trace recorder to the printer.

**Pay attention to `_run`.** Its `finally` block writes a trace when you asked for one,
when a run failed, or when our own code crashed, because a crash is when a trace is
needed most. Ctrl+C is caught there too: it saves the trace, prints `Stopped.` and
exits with 130 instead of showing a traceback. The `EXIT_...` constants at the top are
the only exit codes, and `--help` lists them. Also note that `cli.py` is the only file that chooses a provider, a model
and tools; every layer below receives them.

### `demo.py` (32 lines)

A conversation written in advance for `--demo`: reasoning, a `read` call, then an
answer, all from the fake provider. It shows the whole flow with no key.

---

## The tests

Tests mirror the source folders. A few are worth reading as documentation:

- `tests/test_layers.py` reads every import and enforces the layer rule.
- `tests/agent/test_loop.py` has `assert_everything_is_closed`, run on every loop test,
  which checks the start and end rule inside out.
- `tests/agent/test_agent_events.py` checks that every event survives a JSON round trip.
- `tests/test_secrets.py` runs the whole command against a fake server that tries to
  send the key back, and checks it never reaches a trace or the screen.
- `tests/ai/providers/test_openai.py` is the specification of the adapter: the request
  body, the stream, and how every kind of error is classified.

None of them use the network or a real key.

---

## Is the foundation ready?

**Yes, for the data flow.** A prompt goes down through every layer to a real model and
back up as events, with tools running in between, and every part can be traced. The
contracts between layers are in place and enforced by tests:

- `ai` to `agent`: the `Provider` protocol, `ModelRequest`, `ProviderEvent`, `ErrorInfo`.
- `agent` to above: `Agent.run` and `AgentEvent`.
- `coding` to `agent`: `Tool` and `create_tool`.
- Frontends: events in, nothing else.

**What is still thin or missing**, so you know where the gaps are while reading:

- **Commands.** `agent/commands.py` has `Prompt` and `Cancel`, but nothing takes them
  yet: going down is still a method call, `agent.run(prompt)`, so there is no cancel.
  That comes next in milestone 3.
- **Settings.** `coding/settings.py` loads `~/.harness/settings.json`, and flags go on
  top. Saving comes later, for the settings page.
- **Retries** work, but only as far as the tests with the fake provider show. They
  have not been seen against the real API yet.
- **The `coding` layer** has only `read`. The system prompt is one sentence in `cli.py`.

# Events

Everything a frontend sees. The types are in `src/harness/agent/events.py`, and the
streaming ones come from `src/harness/ai/events.py`.

## Levels

| Level | Means | Events |
|---|---|---|
| **Run** | Everything from one prompt until the agent stops | `RunStarted` / `RunFinished` |
| **Turn** | One model reply, plus the tools it asked for | `TurnStarted` / `TurnFinished` |
| **Request** | Only the part where the model is responding | `RequestStarted` / `RequestFinished` |

A run takes as many turns as the model needs. A turn in which it asks for no tools is the
last one, and the text in that turn is the final answer, unless
[a message is added](#a-message-added-during-a-run) after it.

A turn usually has one request. When a request fails in a way that could work next
time, the loop sends it again in the same turn, with `RetryWaiting` in between. See
[A request that is retried](#a-request-that-is-retried).

A conversation is a series of runs that share one history.

## A complete run

The prompt is "What does the README say?", and the model needs one tool to answer.

```text
RunStarted
├─ MessageAdded                      UserMessage
├─ TurnStarted                       number=1
│  ├─ RequestStarted
│  │  ├─ ReasoningStarted
│  │  │  ├─ ReasoningDelta           "I should read it."
│  │  ├─ ReasoningFinished
│  │  ├─ TextStarted
│  │  │  ├─ TextDelta                "Let me"
│  │  │  ├─ TextDelta                " look."
│  │  ├─ TextFinished
│  │  ├─ ToolCallWritingStarted      call_1, read
│  │  │  ├─ ToolCallWritingDelta     {"path": "READ
│  │  │  ├─ ToolCallWritingDelta     ME.md"}
│  │  ├─ ToolCallWritingFinished     call_1
│  ├─ RequestFinished                usage, request id
│  ├─ MessageAdded                   AssistantMessage: reasoning + text + read call
│  ├─ ToolStarted                    call_1: read, path=README.md
│  ├─ ToolFinished                   call_1: file contents
│  ├─ MessageAdded                   ToolResultMessage for call_1
├─ TurnFinished                      number=1
├─ TurnStarted                       number=2
│  ├─ RequestStarted
│  │  ├─ TextStarted
│  │  │  ├─ TextDelta                "It describes a coding agent."
│  │  ├─ TextFinished
│  ├─ RequestFinished                usage
│  ├─ MessageAdded                   AssistantMessage: the final answer
├─ TurnFinished                      number=2
RunFinished                          reason=done, turns=2
```

Reasoning may have no deltas, because some providers hide it. A frontend can still show
that the model is thinking.

## Who sends what

```text
ai  --ProviderEvent-->  agent loop  --AgentEvent-->  CodingSession  -->  frontend
                        agent       <--run, steer,--  CodingSession  <--  frontend
                                       cancel, ...
```

Events go up and commands come down. A frontend calls the methods of `CodingSession`.
Commands also exist as plain data, for when a server needs them. They are in
`src/harness/agent/commands.py`: `Prompt` starts a run, `Cancel` stops the one that is
going, and `Steer`, `FollowUp` and `Interrupt` are for
[messages during a run](#a-message-added-during-a-run). A cancelled run still finishes
everything it started, and ends with `RunFinished` with reason `cancelled`.

A frontend never talks to the `ai` layer. The loop receives each provider event and
decides what to do with it:

| From the `ai` layer | What the loop does |
|---|---|
| Reasoning, text and tool call writing events | Passes them on unchanged |
| `ResponseFinished` | Sends `RequestFinished` with the usage, then `MessageAdded` |
| `ResponseFailed` | Sends `RequestFinished` with the error. Then, if it can try again, `RetryWaiting` and a new request; if not, it ends the run |

Both carry the provider's request id and how long it says it worked, when it sent them,
and `RequestFinished` passes them on. They are the only details we keep from a reply's
headers.

## A run that fails

The connection drops while the model is writing a tool call. Everything still closes,
from the inside out. The tool never runs, and the incomplete reply is not added to the
history.

```text
RunStarted
├─ MessageAdded                      UserMessage
├─ TurnStarted                       number=1
│  ├─ RequestStarted
│  │  ├─ ToolCallWritingStarted      call_1, read
│  │  │  ├─ ToolCallWritingDelta     {"path": "READ
│  │  ├─ ToolCallWritingFinished     call_1
│  ├─ RequestFinished                error: network, "Connection lost"
├─ TurnFinished                      number=1
RunFinished                          reason=failed, turns=1, the same error
```

## A run that is cancelled

The frontend calls `session.cancel()` while the model is writing text, and keeps reading the events. As after a failure, everything closes from
the inside out, but `RequestFinished` says `cancelled` and has no error or usage.

```text
RunStarted
├─ MessageAdded                      UserMessage
├─ TurnStarted                       number=1
│  ├─ RequestStarted
│  │  ├─ TextStarted
│  │  │  ├─ TextDelta                "I'll rename load to read_a"
│  │  ├─ TextFinished
│  ├─ RequestFinished                cancelled
│  ├─ MessageAdded                   AssistantMessage: the text so far
├─ TurnFinished                      number=1
├─ MessageAdded                      UserMessage: [The user stopped this run.]
RunFinished                          reason=cancelled, turns=1
```

The text the user saw is kept, even if it stops halfway through a word, so they can
refer back to it. Reasoning and tool calls from the unfinished reply are dropped, because
providers can refuse half of one. If there was no text yet, no `AssistantMessage` is
added. The last message tells the model why the work stopped. Its `source` is `harness`,
not `user`, so a frontend can tell it from what the user typed.

A cancel during a retry wait ends the wait, and no new request follows. A cancel after the whole final
answer has arrived changes nothing, and the run ends as `done`. A cancel when nothing is
running is ignored. A run counts as running from the call to `run`, so a cancel also works
before the first event is read. Closing the events before that ends the run too, as if it
had never started. Whenever the events are closed early, a message that the run took but
did not add yet waits again.

A cancel while tools run stops the one that is running and starts no more. Providers
reject a history where a call has no result, so every call still gets one:

```text
│  ├─ ToolStarted                    call_1
│  ├─ ToolFinished                   call_1, its real result
│  ├─ MessageAdded                   ToolResultMessage: its real result
│  ├─ ToolStarted                    call_2
│  ├─ ToolFinished                   call_2, "Cancelled by the user."
│  ├─ MessageAdded                   ToolResultMessage: the same
│  ├─ MessageAdded                   call_3, "Not run: cancelled by the user."
├─ TurnFinished
├─ MessageAdded                      UserMessage: [The user stopped this run.]
```

We stop waiting for a tool, but only the tool can stop its own work. `read` uses a
thread, which cannot be stopped, so it finishes unseen. `find` and `search` stop the
program they started.

## A message added during a run

Between two turns, the loop asks its owner if there is something to add. Every tool call
has its result by then, so providers accept a new message. It comes after `TurnFinished`
and before the next `TurnStarted`:

```text
├─ TurnFinished                      number=1
├─ MessageAdded                      UserMessage: "Check the tests too"
├─ TurnStarted                       number=2
```

The loop also asks after the final answer. With a message to add, the run goes on instead
of ending. It does not ask when no turn can follow: after a cancel, a failure, a reply that
was cut off, or the last turn the limit allows.

The owner is `Agent`, which keeps two lists. **Steering** messages all go in at the first
chance. A **follow-up** goes in after a final answer, one at a time, and only when no
steering waits. It is a new task, so the turn limit starts counting again, but the turn
numbers go on. What is not taken, such as a message that arrives while the run is closing,
stays in the lists. `run_waiting` starts a run with it, and `take_waiting` takes it back.
No event says what is waiting: it would be late, because events only come when the loop
moves. Read `waiting` instead.

### Sending it now

`interrupt` stops the reply, tool or retry wait that is going, so that the steering messages
go in at once. The turn closes as it does after a cancel, but the run goes on:

```text
│  ├─ ToolFinished                   call_1, "Cancelled by the user."
│  ├─ MessageAdded                   ToolResultMessage: the same
├─ TurnFinished                      number=1
├─ MessageAdded                      UserMessage: [The user interrupted this to send a message.]
├─ MessageAdded                      UserMessage: "Use the other file"
├─ TurnStarted                       number=2
```

If the reply and its tools were just done, nothing was stopped and there is no note. A cancel
always wins, also when it comes after the interrupt. After the last turn the limit allows,
the run ends as `turn_limit`. If the steering was taken back in the meantime, there is
nothing to go on with, and the run ends as after a cancel.

## A request that is retried

The first request hits a rate limit before anything comes back, so the loop waits and
sends the same request again. Each attempt is a request of its own, with its own
`RequestStarted` and `RequestFinished`, inside the same turn. `RetryWaiting` comes
between them and says how long the wait is.

```text
├─ TurnStarted                       number=1
│  ├─ RequestStarted
│  ├─ RequestFinished                error: rate_limit, retryable
│  ├─ RetryWaiting                   attempt=1, max_retries=2, wait_seconds=1.2
│  ├─ RequestStarted
│  │  ├─ TextStarted
│  │  │  ├─ TextDelta                "It describes a coding agent."
│  │  ├─ TextFinished
│  ├─ RequestFinished                usage
│  ├─ MessageAdded                   AssistantMessage
├─ TurnFinished                      number=1
```

A request is only sent again if the error is `retryable`, retries are left, and
nothing of the reply was streamed yet. Once text or a tool call has reached the
frontend, the run fails instead, and the user decides. When retries run out, the last
`RequestFinished` is followed by `RunFinished` with reason `failed`, as above.

## Errors

A failure is never only a string. `ResponseFailed`, `RequestFinished` and `RunFinished`
carry an `ErrorInfo` (in `src/harness/ai/errors.py`):

| Field | Means |
|---|---|
| `kind` | What sort of problem: `auth`, `no_credit`, `rate_limit`, `overloaded`, `network`, `bad_request`, `too_long`, `refused`, `broken_stream` or `unknown` |
| `message` | What happened, in the words of whoever reported it, never with the API key |
| `retryable` | Whether sending the same request again could work |
| `retry_after_seconds` | How long the provider asked us to wait, if it said |

Only the adapter turns a provider's errors into these, so a frontend, including one with
no screen, can explain or act on any failure without knowing the provider. Each kind
also has a `hint`, saying what a person could do about it.

## Rules

1. **Every start has an end.** Each `...Started` event is followed by its `...Finished`
   event, even after a failure. "Finished" means it stopped, not that it worked.
2. **`MessageAdded` is the history.** Collect them all and you have exactly the messages
   the next request will send.
3. **Deltas are only for display.** The content comes from `MessageAdded`, even after a
   cancel.
4. **Writing a tool call is not running it.** `ToolCallWriting...` is the model
   producing the request. `ToolStarted` is our code starting work.
5. **Single moments have no pair.** Deltas, `MessageAdded` and `RetryWaiting` happen
   at one point in time, so they need no `...Finished`.

## To add later

- Live progress from a running tool, with the shell tool.
- Events from outside the loop, such as compaction. Tau keeps these in its outer layer.

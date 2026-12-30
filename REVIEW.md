# Review of milestone 3

Range: `bdcde14..6b991f4`. This page is temporary and will not be merged. Line numbers are
those of `main` (`6b991f4`).

**In short:** the known bug is fixed on `claude/fix-unread-run`. The core of stopping,
steering, follow-ups and send now held up well. The most useful things to fix before
closing the milestone are findings 1 to 4 below.

## 1. The bug fix, on `claude/fix-unread-run`

**What it does.** `run` and `run_waiting` now return a small `RunEvents` object instead of
a bare generator (`src/harness/agent/run_events.py`). Its `aclose` notices that no event
was ever read, and then undoes the start:

- the agent is free again;
- a message from `run_waiting` waits again, at the front of the list it came from;
- `TraceRecorder.watch` returns the same object, so this also works for `CodingSession`.

A cancel before the first event still works, and a second `run` while one is busy is still
refused.

**One thing to know:** `RunEvents` has `async for`, `anext` and `aclose`, but not the
`asend` and `athrow` of a generator. Nothing used those.

**How it was tested.** Four tests were added. Three of them failed on the old code. The
fourth guards the other side: a message that a run has begun with is not put back. Then 15
breaks were made in copies, such as losing the message, putting it in the wrong place, or
letting a second `aclose` free the agent from a newer run. A test failed for each one. All
checks pass: 361 passed, 1 skipped (it is for Windows).

## 2. Code findings

"Reproduced" means: with a small script and the fake provider, on the code of `main`.

### Fix now

1. **Ctrl+C with a pipe gives the wrong exit code, loses the trace, and may not stop.**
   `src/harness/cli.py:189` and `:221`. Reproduced.
   - `harness "..." | tee log`, then Ctrl+C: `tee` stops too, so the next `print` fails.
     The exit code is 1 instead of 130, and no trace is saved.
   - `harness "..." 2>&1 | tee log`: `cancel` prints "Stopping." before it calls
     `session.cancel()`. That print fails, so the run is never cancelled. In the test it
     went on until the model had answered, 4.7 seconds later.
   - Suggestion: call `session.cancel()` first. Remember that Ctrl+C was pressed, and use
     that for the exit code and the trace when the reader has left.

2. **`read` opens `.git/config`, which can hold a token.**
   `src/harness/coding/tools/paths.py:26`. Reproduced.
   - A repository cloned with a token in its address has it in that file. `read` sends it
     to the provider and into the trace. `find` and `search` do refuse `.git`.
   - Suggestion: move the `.git` check into `find_allowed_path`. If reading some of `.git`
     is useful, refuse only `config` and `credentials`.

3. **Ctrl+Q and Ctrl+C do nothing while the settings page is open.**
   `src/harness/frontends/terminal.py:81`. Reproduced.
   - After `/settings`, neither Ctrl+Q nor Ctrl+C twice leaves the app. A run in the
     background cannot be stopped either, until Escape closes the page.
   - Cause: Textual skips the app's bindings under a modal screen, unless they have
     `priority=True`. Textual's own Ctrl+Q has that, and ours replaced it.
   - Suggestion: `priority=True` for Ctrl+Q, and a Ctrl+C binding on the settings page.

4. **`find` and `search` act as if links do not exist.**
   `src/harness/coding/tools/ripgrep.py:47`. Reproduced.
   - With `CLAUDE.md` as a link to `AGENTS.md`, `find` for `CLAUDE.md` says "No files."
     and listing the folder leaves it out, but `read` opens it. The model will say that the
     file does not exist.
   - Suggestion: at least say in both descriptions that links are skipped. ripgrep's
     `--follow` would find them. `name_if_searchable` refuses links that lead outside,
     but ripgrep would still walk those folders, and it returns the real name.

### Check with a real model, then decide

5. **After a reply that was cut off while thinking, the conversation may be stuck.**
   `src/harness/ai/providers/openai.py:228`. Partly reproduced.
   - Reproduced: a `max_tokens` reply with only reasoning goes into the history, and the
     next request sends that reasoning with nothing after it.
   - Not checked: whether OpenAI refuses that. If it does, every later prompt fails with
     `bad_request`, because the history only grows.
   - Suggestion: leave out reasoning at the end of a message that nothing follows.

6. **A reply that is cut off inside a tool call is reported as broken.**
   `src/harness/ai/providers/openai.py:458`. Reproduced with an invented stream.
   - If OpenAI sends the half call as a finished item, its arguments are not valid JSON.
     The run then fails as `unknown`, "arguments are not a JSON object", instead of
     ending as `max_tokens`. Not checked: whether OpenAI really sends it this way.
   - This is rare, because nothing sets a limit on the output yet.

### Later

7. **Closing a run early can still lose messages.**
   `src/harness/agent/agent.py:75` and `:161`. Reproduced.
   - Closed after `RunStarted` but before its first `MessageAdded`, a message from
     `run_waiting` is in neither the history nor the waiting list. The same happens to the
     second of two steering messages, if the run is closed after the first is added.
   - The fix in part 1 only covers a run that was never read, as asked. Suggestion: take a
     message off the list only when its `MessageAdded` goes by.

8. **`interrupt` followed by `take_waiting` leaves an odd history.**
   `src/harness/agent/loop.py:156`. Reproduced.
   - The model reads "[The user interrupted this to send a message.]", but no message
     follows, and it gets a new request anyway. The terminal app never does this, but a
     script can.

9. **A zero byte or a huge pattern makes `find` and `search` crash.**
   `src/harness/coding/tools/ripgrep.py:57`. Reproduced.
   - The model gets "The tool crashed. ValueError: embedded null byte", and the log gets a
     traceback. Nothing else breaks. Suggestion: turn both into a `ToolError`.

10. **The adapter can leave out a `...Finished` event.**
    `src/harness/ai/providers/openai.py:425`. Reproduced.
    - The block is taken off the open list before its content is checked. If the content has
      a wrong shape, its `TextFinished` is never sent, although `ai/events.py` promises it.
      The loop adds it, so frontends do not notice. Suggestion: check first, then take it
      off.

11. **`harness --help` does not work with a broken settings file.**
    `src/harness/cli.py:67`. Reproduced. It was already so before milestone 3.
    - It prints the problem in the file and exits with 2. That is just when someone may
      want the help.

## 3. Comment findings

Not finished yet.

## 4. Breaks that no test caught

64 breaks were made in copies, one at a time: 44 in the agent and the loop, 3 in the
session, 13 in the terminal app and 4 in the command. Tests caught 56. The other 8:

**Worth a test:**

- `frontends/terminal.py:212`: `_stopping` is never set back to False. After one Escape,
  later runs would show no activity, and late messages would go back to the box.
- `agent/loop.py:218`: an empty text block is kept. A cancel just after `TextStarted` would
  then put an empty assistant message in the history and send it.
- `agent/loop.py:336`: after a cancel during a retry wait, one more `RequestStarted` and
  `RequestFinished` are sent. `docs/events.md` says that no new request follows.
- `frontends/terminal.py:241`: the list of waiting messages is not updated during a run, so
  a message that was taken still shows as waiting.
- `frontends/terminal.py:237`: "Stopping..." is replaced by the next activity.

**No test needed, because nothing changes:**

- `agent/agent.py:119` and `:128`: without `if self._running`, everything still works,
  because each run gets a new `StopSignal`. The checks could go.
- `agent/loop.py:172`: clearing the interrupt before or after taking the messages is the
  same, because nothing can happen in between.

## 5. Not checked

- No real model was used, so nothing here says how OpenAI really behaves.
- Everything ran on Linux with Python 3.12. The code for Windows was only read.
- The terminal app was only driven by tests, not used by hand in a real terminal.
- The range was read once in full, and once more by the `/code-review` skill at medium
  level. The tests were read less closely than the code.

## 6. Still to do before closing milestone 3

**The one real run against OpenAI, together with the owner.** It was not done here.

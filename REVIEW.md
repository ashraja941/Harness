# Review of milestone 3

Range: `bdcde14..6b991f4`. This page is temporary and will not be merged. Line numbers are
those of `main` (`6b991f4`).

**In short:** the known bug is fixed on `claude/fix-unread-run`. The core of stopping,
steering, follow-ups and send now held up well. The most useful things to fix before
closing the milestone are findings 1 to 5 below.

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

4. **Scrolling up and back down can empty the terminal app's screen.**
   `src/harness/frontends/transcript.py:217`. Reproduced.
   - With 60 short messages, scroll to the top, go back to the bottom, and add one message:
     only 1 widget is left, where about 30 should fill three screens. The rest comes back
     by scrolling up.
   - Cause: the total height includes the margins between items, but the height that is
     subtracted for each item does not. So too many items are removed.
   - The test at `tests/frontends/test_terminal.py:519` only checks for fewer than 40
     widgets, and 1 is also fewer than 40. It needs a lower limit too.
   - Suggestion: use the position of each widget, `widget.virtual_region.bottom`, instead
     of adding up heights.

5. **`find` and `search` act as if links do not exist.**
   `src/harness/coding/tools/ripgrep.py:47`. Reproduced.
   - With `CLAUDE.md` as a link to `AGENTS.md`, `find` for `CLAUDE.md` says "No files."
     and listing the folder leaves it out, but `read` opens it. The model will say that the
     file does not exist.
   - Suggestion: at least say in both descriptions that links are skipped. ripgrep's
     `--follow` would find them. `name_if_searchable` refuses links that lead outside,
     but ripgrep would still walk those folders, and it returns the real name.

### Check with a real model, then decide

6. **After a reply that was cut off while thinking, the conversation may be stuck.**
   `src/harness/ai/providers/openai.py:228`. Partly reproduced.
   - Reproduced: a `max_tokens` reply with only reasoning goes into the history, and the
     next request sends that reasoning with nothing after it.
   - Not checked: whether OpenAI refuses that. If it does, every later prompt fails with
     `bad_request`, because the history only grows.
   - Suggestion: leave out reasoning at the end of a message that nothing follows.

7. **A reply that is cut off inside a tool call is reported as broken.**
   `src/harness/ai/providers/openai.py:458`. Reproduced with an invented stream.
   - If OpenAI sends the half call as a finished item, its arguments are not valid JSON.
     The run then fails as `unknown`, "arguments are not a JSON object", instead of
     ending as `max_tokens`. Not checked: whether OpenAI really sends it this way.
   - This is rare, because nothing sets a limit on the output yet.

### Later

8. **Closing a run early can still lose messages.**
   `src/harness/agent/agent.py:75` and `:161`. Reproduced.
   - Closed after `RunStarted` but before its first `MessageAdded`, a message from
     `run_waiting` is in neither the history nor the waiting list. The same happens to the
     second of two steering messages, if the run is closed after the first is added.
   - The fix in part 1 only covers a run that was never read, as asked. Suggestion: take a
     message off the list only when its `MessageAdded` goes by.

9. **`interrupt` followed by `take_waiting` leaves an odd history.**
   `src/harness/agent/loop.py:156`. Reproduced.
   - The model reads "[The user interrupted this to send a message.]", but no message
     follows, and it gets a new request anyway. The terminal app never does this, but a
     script can.

10. **A zero byte or a huge pattern makes `find` and `search` crash.**
   `src/harness/coding/tools/ripgrep.py:57`. Reproduced.
   - The model gets "The tool crashed. ValueError: embedded null byte", and the log gets a
     traceback. Nothing else breaks. Suggestion: turn both into a `ToolError`.

11. **The adapter can leave out a `...Finished` event.**
    `src/harness/ai/providers/openai.py:425`. Reproduced.
    - The block is taken off the open list before its content is checked. If the content has
      a wrong shape, its `TextFinished` is never sent, although `ai/events.py` promises it.
      The loop adds it, so frontends do not notice. Suggestion: check first, then take it
      off.

12. **`harness --help` does not work with a broken settings file.**
    `src/harness/cli.py:67`. Reproduced. It was already so before milestone 3.
    - It prints the problem in the file and exits with 2. That is just when someone may
      want the help.

## 3. Comment findings

Three fresh agents judged the comments, and each finding below was checked against the
code. No comment was changed. No comment only repeated the code. Two agents also found the
bug of part 1 by themselves, and one found code finding 4 behind a comment.

### Wrong

- `src/harness/agent/events.py:83`: `cancelled` is "True if a frontend sent Cancel". An
  interrupt sets it too. -> "True if the user cancelled or interrupted before the response
  was complete."
- `src/harness/agent/events.py:62`: `TurnFinished` says that the model replied and its tools
  ran. It is also sent after a failure or a cancel. -> "The turn has stopped, whether or not
  the model replied and its tools ran."
- `src/harness/agent/commands.py:22`, `src/harness/agent/agent.py:116` and
  `src/harness/coding/session.py`, `cancel`: the run "ends with the reason `cancelled`". ->
  Add: "or `done` if the final answer was already complete."
- `src/harness/agent/agent.py:125` and `CodingSession.interrupt`: "the run does not end". It
  does in the last turn. -> "the run goes on, unless this was the last turn that `max_turns`
  allows". The same for `run_loop`, `src/harness/agent/loop.py:108`.
- `src/harness/coding/session.py:138` and `Agent.follow_up`: a follow-up also stays waiting
  after a reply that was cut off, and after an answer in the last allowed turn. -> "It stays
  in `waiting` if the run ends without taking it: after a failure, a cancel, a reply that
  was cut off, or the last turn it may take."
- `src/harness/agent/events.py:16`: "Collecting every MessageAdded gives exactly the
  conversation history." -> Add that a history given at the start is not reported.
- `src/harness/ai/json.py:16`: `parse_json` "Raises json.JSONDecodeError". For bytes that are
  not text it raises UnicodeDecodeError. -> "Raises ValueError if it is not JSON:
  JSONDecodeError, or UnicodeDecodeError for bytes that are not text."
- `src/harness/ai/events.py:132`: `ResponseFinished.request_id` is None "for example when the
  connection failed". A finished response had a connection. -> Delete that part.
- `src/harness/ai/messages.py:89`: no tool calls "means it has finished". -> Add: "unless the
  message is incomplete."
- `src/harness/coding/settings.py:113`: `apply_overrides` checks "like the file". It refuses
  unknown names, which the file only warns about, and names with dots do not work. -> Say
  so.
- `src/harness/coding/session.py:7`: "This file only connects the parts." It also finds the
  key and reads `.env`. -> Delete the sentence, or move that code to its own file.
- `src/harness/frontends/transcript.py:117`: "At once, so the agent never waits for the
  timer." It never would. -> "Now, because _draw adds to the last item, and soon that is
  another one."
- `src/harness/frontends/transcript.py:9` and `:279`: a failed tool becomes a "problem" item
  that shows its text, not its size. -> Say so in both.
- `src/harness/frontends/terminal.py:217`: "a run for each message that came too late". One
  run takes them all. -> "and then another one if messages came too late for it".
- `src/harness/cli.py:239`: the clock of Windows does not matter, because the name only has
  whole seconds. -> "The time only has seconds. The random part keeps two runs in the same
  second from sharing a file."
- `src/harness/cli.py:149`: "saved for the same reasons as after a single prompt". A stopped
  run saves a trace after a single prompt, but not in the app. -> Say so, or change the
  condition if that is not intended.
- `pyproject.toml:47`: "The most complex function today" is 16, not 17. -> Set it to 16.
- `pyproject.toml:74`: only describes `explicit-override`. -> Give `mutable-override` its own
  line: "A subclass may not narrow the type of an attribute that can be changed."
- `tests/coding/tools/test_read.py:135`: skipped because "these names only work on Windows".
  The check works on every system, and the test passes on Linux. -> Delete the `skipif`.
- `tests/coding/test_settings.py:43`: "nothing may be left blank", but the settings of `read`
  are not checked. -> Go through every group in `$defs`.
- `tests/conftest.py:23`: "Refuse every real request". Only async ones are refused. -> Also
  patch `httpx.HTTPTransport.handle_request`.
- Small: `tests/frontends/test_terminal.py:496` and `:519`, the items have two rows, not the
  screens. `tests/test_secrets.py:29`, there are three extra headers, not two.
  `tests/ai/providers/test_openai.py:468`, the section also has errors inside the stream.

### Excuses, with the smallest fix

- `src/harness/agent/cancel.py:64`: "No item may be None." -> Let the type say it:
  `until_cancelled[T: DataModel]`. mypy accepts that for `src`.
- `src/harness/agent/loop.py:195`: an interrupted turn "also ends as `cancelled`", and the
  caller has to undo it. -> A small private type for "this turn was stopped", which
  `run_loop` turns into the right ending. This is a matter of taste: the code works.
- `tests/coding/tools/test_file_types.py:44`: skips macOS, because "we know none of" its
  programs. -> Add the usual two signatures to `_OTHERS`. Not tested on macOS.

### Will go stale

- `src/harness/agent/cancel.py:3` names `Agent.cancel` and `Agent.interrupt`. -> "A cancel or
  an interrupt sets the flag of a StopSignal."
- `tests/agent/test_agent.py:353` says what the terminal app sends. -> "A message that cannot
  wait."
- `src/harness/frontends/transcript.py:53`: "Drawing 20 times" follows from the value above
  it. -> "Drawing less often looks the same."

### Missing

- `# type: ignore` without a reason: `tests/ai/test_messages.py:67`,
  `tests/agent/test_loop.py:94` and `tests/coding/tools/test_ripgrep.py:22`.
- `pyproject.toml:58`: why tests may use the forbidden imports.
- `pyproject.toml:13`: why the version of `ripgrep-bin` is fixed. `docs/plan.md` has the
  reason, but someone who updates the versions will not see it.
- `src/harness/coding/session.py:176`: that an empty variable counts as set, on purpose.
- `src/harness/coding/settings.py:94`: that `resolve()` keeps a link to the settings file a
  link. There is no test for it either.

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
  level. The tests were read less closely than the code, except by the comment judges.

## 6. Still to do before closing milestone 3

**The one real run against OpenAI, together with the owner.** It was not done here.

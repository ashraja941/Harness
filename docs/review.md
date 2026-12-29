# Review: what is left to decide

Found while trying to break the harness. What was fixed is in the git history. Move each
item below to Linear, or decide against it, and then delete this page.

## Problems that are not fixed

Each needs a decision. The first two matter most.

1. **A refusal looks like an empty answer.** When OpenAI's model refuses, it sends a
   `refusal` part instead of text. `openai.py` skips it, so the run ends as `done` with
   nothing in it. Suggestion: end the run as `failed`, with the kind `refused`.
2. **A run that is closed before its first event blocks the session for good.** After
   `run = session.run("x")` and `await run.aclose()`, each later `run` says "already
   working". Python does not run a generator's `finally` if it never started. Our own
   applications never do this, but a user of the SDK could.
3. **Ctrl+C leaves a trace without closing events.** `RunFinished` is missing after
   Ctrl+C on a single prompt, although each start should have an end.
4. **Leaving a run early closes the connection a little late.** `aclose()` returns before
   the provider's stream is closed. It closes a moment later.
5. **`harness ... | head` ends in a `BrokenPipeError` traceback.**
6. **Files with secrets other than `.env` can be read,** such as `.envrc`, `prod.env` or
   a private key. Whatever is read goes to the provider.
7. **`export OPENAI_API_KEY=...` in `.env` is not understood.** The error says that there
   is no key.
8. **A prompt with bytes that are not UTF-8 cannot be sent or saved.** It is rare, and only
   possible from a shell on Linux or macOS.
9. **Page Down in a dropdown that has just opened can crash the settings page.** Seen once,
   in a very narrow terminal. The bug is in Textual (`_option_list.py`).

What held up: 22,000 random runs with failures, retries and cancels kept every rule in
`events.md`, and 7,000 random files read page by page came back exactly.

## Running the tests

| When | Command | Time |
|---|---|---|
| While editing | `uv run pytest tests/agent`, or any folder or file | under 1.5 s |
| Everything but the screens | `uv run pytest --ignore tests/frontends` | 2 s |
| After a failure | `uv run pytest --lf`, with `-x` to stop at the first | |
| Before handing over | `uv run python scripts/check.py` | 7 s, was 10 s |
| At the end of a milestone | `uv run --with pytest-randomly pytest` | 7 s |

A part is fine while editing. Run everything after changing `ai` or `agent`, because all
other layers are built on them.

**Do later, when it is needed**

- **Run tests in parallel** with `pytest-xdist` and `-n auto`, once pytest takes over 15 s.
  It already works, and takes 3 s instead of 6 s. That does not earn a dependency yet.
  Never use `--dist loadfile`: one file has most of the slow tests.
- **Run ruff, mypy and pytest at the same time,** if mypy often has to start cold. It
  saves 5 s then, and nothing otherwise.
- **Continuous integration,** on Linux and Windows, once more than one person or machine
  pushes. There is none now.

**Do not do**

- **Choosing tests automatically,** with `pytest-testmon`, `pytest-picked` or the layers.
  The slow tests are at the top layer, so almost every change selects them anyway.
- **Markers for slow tests.** The folders already separate them.
- **A coverage target.** Coverage is 98%. Breaking the code on purpose says more.

**Worth a test:** both buttons of the settings page, `/exit`, `/settings` with a broken
file, the retry note in the terminal app, and a 429 without a known code.

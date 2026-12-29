# Review: what is left to decide

Found while trying to break the harness. What was fixed is in the git history. Move each
item below to Linear, or decide against it, and then delete this page.

## Problems that are not fixed

1. **Leaving a run early closes the connection a little late.** `aclose()` returns before
   the provider's stream is closed. It closes a moment later.
2. **Ctrl+C on a single prompt leaves a trace without closing events.** `RunFinished` is
   missing, although each start should have an end.
3. **`export OPENAI_API_KEY=...` in `.env` is not understood.** The error says that there
   is no key.
4. **Page Down in a dropdown that has just opened can crash the settings page.** Seen once,
   in a very narrow terminal. The bug is in Textual (`_option_list.py`), so wait for a
   new version.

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

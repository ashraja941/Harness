"""The full-screen terminal app: a conversation above a box to type in.

Textual redraws the screen and calls the methods here when a key is pressed. The agent
works in a Textual worker, which is an asyncio task beside the one that handles keys.
That is why you can type while the agent works:

    keys    -> PromptBox -> on_prompt_box_submitted -> _start, or if a run is going,
                                                       session.steer or follow_up
    _start  -> session.run(prompt) -> its events, given to a worker
    worker  -> _work -> each event -> Transcript.show

The CodingSession keeps the conversation and the messages that wait for their turn. The
app only draws them.

To stay quick, nothing here may take long: while one method works, no key is handled.
Slow work belongs in a worker that waits with `await`, or in a thread.
"""

import re
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from time import monotonic
from typing import ClassVar, override

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widgets import Footer, Static, TextArea

from harness.agent.events import AgentEvent, MessageAdded, RunFinished
from harness.coding.session import CodingSession
from harness.coding.settings import SettingsError
from harness.frontends.settings_page import SettingsPage
from harness.frontends.text import one_line, remove_controls
from harness.frontends.transcript import Item, Transcript, describe_activity

READY = "Ready"
LEAVE_SECONDS = 2.0
"""How soon the second Ctrl+C has to follow the first."""


class PromptBox(TextArea):
    """A text box. Enter sends, Tab sends for later, and Ctrl+J starts a new line."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("tab", "submit(True)", "Send for later"),
        Binding("pageup", "app.scroll_transcript(-1)", "Scroll up", show=False),
        Binding("pagedown", "app.scroll_transcript(1)", "Scroll down", show=False),
    ]

    class Submitted(Message):
        """The user pressed Enter, or Tab for a follow-up."""

        def __init__(self, text: str, follow_up: bool) -> None:
            super().__init__()
            self.text = text
            self.follow_up = follow_up

    def action_submit(self, follow_up: bool) -> None:
        # Clear at once: whatever is typed next belongs to the next message.
        text = self.text
        self.clear()
        self.post_message(self.Submitted(text, follow_up))

    def on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            self.action_submit(follow_up=False)
        elif event.key in ("ctrl+j", "shift+enter"):
            self.insert("\n")
        else:
            return  # TextArea handles every other key.
        event.stop()
        event.prevent_default()


class TerminalApp(App[None]):
    """Shows one conversation and passes on what the user wants."""

    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "stop", "Stop"),
        Binding("ctrl+j", "none", "New line"),  # Handled in PromptBox.
        # Only gets here if no text is selected. Otherwise it copies that text.
        Binding("ctrl+c", "stop_or_leave", "Stop, twice to quit", show=False),
        # Priority, or it would not work while the settings page is open.
        Binding("ctrl+q", "quit", "Quit", priority=True),
    ]
    CSS = """
    Transcript { height: 1fr; }
    #waiting { height: auto; max-height: 6; padding: 0 1; color: $text-warning; }
    #status { height: 1; padding: 0 1; color: $text-muted; }
    /* Textual crashes when the box is too narrow for its border. */
    PromptBox { height: auto; max-height: 10; min-width: 12; }
    """

    def __init__(
        self,
        session: CodingSession,
        settings_path: Path,
        *,
        greeting: Sequence[str] = (),
    ) -> None:
        super().__init__()
        self._session = session
        self._settings_path = settings_path
        self._greeting = greeting

        self._transcript = Transcript()
        self._waiting_list = Static(id="waiting", markup=False)
        self._status = Static(READY, id="status", markup=False)
        self._box = PromptBox(
            placeholder="Ask something. /settings changes settings, /exit leaves."
        )

        self._busy = False
        self._stopping = False
        self._leaving = False
        self._leave_until = 0.0
        """Until this time, Ctrl+C leaves."""

    # What is on the screen, from top to bottom.

    @override
    def compose(self) -> ComposeResult:
        yield self._transcript
        yield self._waiting_list
        yield self._status
        yield self._box
        yield Footer()

    async def on_mount(self) -> None:
        self._show_waiting()
        self._box.focus()
        for line in self._greeting:
            await self._transcript.add(Item("note", remove_controls(line)))

    # What the user can do.

    async def on_prompt_box_submitted(self, message: PromptBox.Submitted) -> None:
        text = message.text.strip()
        if not text:
            if not message.follow_up:
                self._session.interrupt()  # Sends what is waiting now.
            return
        if text == "/exit":
            await self.action_quit()
        elif text == "/settings":
            self._open_settings()
        elif re.fullmatch(r"/\w+", text):
            # Probably a typo, so give it back instead of sending it to the model.
            self._set_box_text(text + self._box.text)
            self.notify(f"There is no command {text}", severity="warning", markup=False)
        elif self._busy:
            if message.follow_up:
                self._session.follow_up(text)
            else:
                self._session.steer(text)
            self._show_waiting()
        else:
            self._start(text)

    def action_stop(self) -> None:
        """Stop the run. Its closing events still arrive, and `_work` shows them."""
        if self._busy:
            self._stopping = True
            self._status.update("Stopping...")
            self._session.cancel()

    def action_stop_or_leave(self) -> None:
        """Stop the run, or else clear the box. A second time soon after leaves."""
        if monotonic() < self._leave_until:
            self.exit()
            return
        self._leave_until = monotonic() + LEAVE_SECONDS
        if self._busy:
            self.action_stop()
        elif not isinstance(self.screen, SettingsPage):  # Which would cover the box.
            self._box.clear()
        self.notify("Press Ctrl+C again to leave.", timeout=LEAVE_SECONDS)

    @override
    async def action_quit(self) -> None:
        """Leave, after stopping a run that is going. Asking twice leaves at once."""
        if self._busy and not self._leaving:
            self._leaving = True
            self.action_stop()
        else:
            self.exit()

    def action_scroll_transcript(self, direction: int) -> None:
        if direction < 0:
            self._transcript.scroll_page_up(animate=False)
        else:
            self._transcript.scroll_page_down(animate=False)

    def _open_settings(self) -> None:
        try:
            page = SettingsPage(self._settings_path)
        except SettingsError as error:
            self.notify(str(error), severity="error", markup=False)
            return
        self.push_screen(page, self._settings_closed)

    def _settings_closed(self, saved: bool | None) -> None:
        if saved:
            self.notify("Saved. The next conversation uses the new settings.")

    # The agent's side.

    def _start(self, prompt: str) -> None:
        self._busy = True
        self._stopping = False
        # Not in the worker, which starts a little later: Escape has to work at once.
        self.run_worker(self._work(self._session.run(prompt)))

    async def _work(self, run: AsyncIterator[AgentEvent]) -> None:
        """Show a run, and then another one if messages came too late for it."""
        next_run: AsyncIterator[AgentEvent] | None = run
        while next_run is not None:
            answered = await self._show_run(next_run)
            next_run = None
            if self._leaving:
                self.exit()
                return
            if answered and not self._stopping:
                next_run = self._session.run_waiting()
            else:
                self._return_waiting()
            self._show_waiting()
        self._busy = False
        self._status.update(READY)

    async def _show_run(self, run: AsyncIterator[AgentEvent]) -> bool:
        """Show a run until the agent stops. True if it ended with an answer."""
        answered = False
        async for event in run:
            if not self._stopping and (activity := describe_activity(event)):
                self._status.update(activity)
            await self._transcript.show(event)
            if isinstance(event, MessageAdded):
                self._show_waiting()  # It may be one that was waiting.
            if isinstance(event, RunFinished):
                answered = event.reason == "done"
        return answered

    def _return_waiting(self) -> None:
        """Put waiting messages back in the box. They were written for a run that did
        not go as planned, so the user decides whether to still send them."""
        waiting = self._session.take_waiting()
        texts = [*waiting.steering, *waiting.follow_ups]
        if texts:
            draft = [self._box.text] if self._box.text.strip() else []
            self._set_box_text("\n\n".join([*texts, *draft]))

    def _set_box_text(self, text: str) -> None:
        self._box.text = text
        self._box.move_cursor(self._box.document.end)

    def _show_waiting(self) -> None:
        waiting = self._session.waiting
        lines = [one_line(f"Waiting: {text}") for text in waiting.steering]
        lines += [one_line(f"For later: {text}") for text in waiting.follow_ups]
        self._waiting_list.update("\n".join(lines))
        self._waiting_list.display = bool(lines)

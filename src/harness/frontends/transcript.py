"""The conversation on screen: turns each event into something to look at.

An event first changes the list of items, which is plain data, and then the screen:

    MessageAdded (your prompt)      a "user" item: your text, in a coloured block
    ReasoningStarted ... Finished   a "note" item: one grey line
    TextStarted                     an "answer" item: an empty Markdown widget
    TextDelta                       more text in it, drawn in batches
    ToolStarted, ToolFinished       a "note" item, which is updated with the result
    RetryWaiting, RunFinished       a "note" or "problem", if there is something to say

Only the newest items have widgets. Every widget makes each redraw slower, even far off
the screen, and one answer needs dozens of them. Scrolling to the top builds the ones
before. They are removed again when something is added while you are at the bottom, so
a long conversation stays as quick as a new one.
"""

from dataclasses import dataclass
from typing import Literal, override

from textual.containers import VerticalScroll
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Markdown, Static

from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RequestStarted,
    RetryWaiting,
    RunFinished,
    RunStarted,
    ToolFinished,
    ToolStarted,
)
from harness.ai.events import (
    ReasoningDelta,
    ReasoningFinished,
    ReasoningStarted,
    TextDelta,
    TextFinished,
    TextStarted,
    ToolCallWritingStarted,
)
from harness.ai.messages import ToolCallBlock, ToolResultMessage, UserMessage
from harness.frontends.text import one_line, remove_controls

KEEP_SCREENS = 3
"""The newest items keep their widgets, enough of them to fill this many screens."""
LOAD_ITEMS = 20
"""How many earlier items are built when you scroll to the top."""
SECONDS_BETWEEN_DRAWS = 0.05
"""A model can send hundreds of pieces a second. Drawing 20 times looks the same."""


@dataclass
class Item:
    """One thing in the conversation, whether or not it has a widget now."""

    style: Literal["user", "answer", "note", "problem"]
    text: str


class Transcript(VerticalScroll, can_focus=False):
    """A scrolling list of everything said and done."""

    DEFAULT_CSS = """
    Transcript { padding: 0 1; }
    Transcript > .user { background: $primary 20%; padding: 0 1; margin: 1 0; }
    Transcript > .note { color: $text-muted; }
    Transcript > .problem { color: $text-error; }
    Transcript > Markdown { margin: 1 0 0 0; padding: 0; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.items: list[Item] = []
        """Everything in the conversation, oldest first."""
        self._first = 0
        """The first item with a widget. All the later ones have one too."""
        self._loading = False

        self._waiting_for_prompt = False
        self._thought = ""
        self._tool_name = ""
        # Text that arrived but is not drawn yet, and the timer that will draw it.
        self._undrawn: list[str] = []
        self._draw_timer: Timer | None = None

    # Turning events into items.

    async def show(self, event: AgentEvent) -> None:
        """Draw one event. Events that add nothing to look at are ignored."""
        match event:
            case RunStarted():
                self._waiting_for_prompt = True
                if self.is_anchored:
                    self.anchor()  # Back to the bottom, wherever the user was.
                await self._remove_old_widgets()
            case MessageAdded(message=UserMessage() as message):
                # Only the first one is the prompt. A cancelled run ends with a note
                # to the model, which RunFinished already says in our own words.
                if self._waiting_for_prompt:
                    await self.add(Item("user", remove_controls(message.content)))
                    self._waiting_for_prompt = False

            case ReasoningStarted():
                self._thought = ""
                await self.add(Item("note", "Thinking..."))
            case ReasoningDelta():
                self._thought += event.text
            case ReasoningFinished():
                self._change_last(Item("note", one_line(f"Thought: {self._thought}")))

            case TextStarted():
                await self.add(Item("answer", ""))
            case TextDelta():
                self._undrawn.append(remove_controls(event.text))
                if self._draw_timer is None:
                    self._draw_timer = self.set_timer(SECONDS_BETWEEN_DRAWS, self._draw)
            case TextFinished():
                await self._draw()  # At once, so the agent never waits for the timer.

            case ToolStarted():
                self._tool_name = describe_call(event.call)
                await self.add(Item("note", f"> {self._tool_name}"))
            case ToolFinished():
                result = describe_result(event.result)
                style: Literal["note", "problem"] = (
                    "problem" if event.result.is_error else "note"
                )
                self._change_last(Item(style, f"> {self._tool_name}: {result}"))

            case RetryWaiting():
                text = (
                    f"The request failed. Retry {event.attempt} of "
                    f"{event.max_retries} in {event.wait_seconds:.1f}s."
                )
                await self.add(Item("note", text))
            case RunFinished():
                if ending := describe_ending(event):
                    await self.add(ending)
            case _:
                pass

    async def add(self, item: Item) -> None:
        """Add an item at the end, and its widget."""
        self.items.append(item)
        await self.mount(create_widget(item))
        await self._remove_old_widgets()

    def _change_last(self, item: Item) -> None:
        """Replace the last item, which must be a line, such as when a tool is done."""
        self.items[-1] = item
        line = self.children[-1]
        if isinstance(line, Static):
            line.update(item.text)
            line.set_classes(item.style)

    async def _draw(self) -> None:
        """Add the text that arrived since the last time to the last answer."""
        if self._draw_timer is not None:
            self._draw_timer.stop()
            self._draw_timer = None
        text = "".join(self._undrawn)
        self._undrawn.clear()
        if text:
            self.items[-1].text += text
            answer = self.children[-1]
            if isinstance(answer, Markdown):
                await answer.append(text)

    # Which items have widgets, and where the view is.

    def on_resize(self) -> None:
        self._follow_if_needed()

    def watch_virtual_size(self) -> None:
        """Textual calls this when the height of the content changes."""
        self._follow_if_needed()

    def _follow_if_needed(self) -> None:
        """Stay at the bottom once the content is taller than the screen.

        Textual calls this an anchor. It lets go when the user scrolls up, and holds on
        again at the bottom. With too little content to scroll, it would push that down.
        """
        height = self.container_size.height  # 0 until the first layout is done.
        overflows = 0 < height < self.virtual_size.height
        if overflows != self.is_anchored:
            self.anchor(overflows)
            if not overflows:
                self.scroll_y = 0

    @override
    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if new_value <= 0 < old_value and self._first > 0 and not self._loading:
            self._loading = True
            self.run_worker(self._load_earlier())

    async def _load_earlier(self) -> None:
        """Build widgets for the items before the first one, without moving the view."""
        first = max(0, self._first - LOAD_ITEMS)
        widgets = [create_widget(item) for item in self.items[first : self._first]]
        self._first = first
        top = self.children[0]
        before = top.virtual_region.y
        await self.mount_all(widgets, before=0)

        def keep_the_view() -> None:
            added = top.virtual_region.y - before
            self.scroll_to(y=self.scroll_y + added, animate=False, immediate=True)
            self._loading = False

        self.call_after_refresh(keep_the_view)

    async def _remove_old_widgets(self) -> None:
        """Remove the widgets of old items, unless the user is looking further up."""
        if self._loading or self.scroll_y < self.max_scroll_y:
            return
        height_left = self.virtual_size.height
        old: list[Widget] = []
        for widget in self.children[:-1]:
            height_left -= widget.outer_size.height
            if height_left < KEEP_SCREENS * self.container_size.height:
                break
            old.append(widget)
        if old:
            self._first += len(old)
            await self.remove_children(old)


def create_widget(item: Item) -> Widget:
    if item.style == "answer":
        return Markdown(item.text)
    # markup=False, or text such as "[red]" would be taken as formatting.
    return Static(item.text, markup=False, classes=item.style)


def describe_ending(event: RunFinished) -> Item | None:
    """Why the run stopped, or None if it simply finished."""
    if event.error is not None:
        error = event.error
        text = f"Error ({error.kind}): {error.message}\n{error.hint}"
        return Item("problem", remove_controls(text))
    match event.reason:
        case "cancelled":
            return Item("note", "Stopped.")
        case "max_tokens":
            return Item("problem", "The reply was cut off: it got too long.")
        case "turn_limit":
            return Item("problem", f"Stopped at the limit of {event.turns} turns.")
        case _:
            return None


def describe_activity(event: AgentEvent) -> str | None:
    """What the agent is doing from this event on, or None if that did not change."""
    match event:
        case RequestStarted():
            return "Waiting for the model..."
        case ReasoningStarted():
            return "Thinking..."
        case TextStarted():
            return "Writing..."
        case ToolCallWritingStarted():
            return one_line(f"Preparing to use {event.name}...")
        case ToolStarted():
            return one_line(f"Running {event.call.name}...")
        case RetryWaiting():
            return "Waiting to try again..."
        case _:
            return None


def describe_call(call: ToolCallBlock) -> str:
    """Such as `read README.md`."""
    values = " ".join(str(value) for value in call.arguments.values())
    return one_line(f"{call.name} {values}")


def describe_result(result: ToolResultMessage) -> str:
    """The size of a result, because all of it would bury the conversation."""
    if result.is_error:
        return one_line(result.content)
    count = len(result.content.splitlines())
    return "1 line" if count == 1 else f"{count} lines"

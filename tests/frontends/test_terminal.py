"""The full-screen app, driven by a simulated keyboard and a fake model."""

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from time import monotonic
from typing import override

import pytest
from keyboard import press
from textual.await_complete import AwaitComplete
from textual.events import Key
from textual.pilot import Pilot
from textual.widgets import Markdown, Static

import harness.frontends.terminal
from harness.agent.events import (
    AgentEvent,
    MessageAdded,
    RunFinished,
    RunStarted,
    TurnFinished,
)
from harness.ai.errors import ErrorInfo
from harness.ai.events import ProviderEvent, ResponseFailed, ResponseOutcome
from harness.ai.messages import (
    AssistantMessage,
    ReasoningBlock,
    TextBlock,
    ToolCallBlock,
    UserMessage,
)
from harness.ai.provider import ModelRequest
from harness.ai.providers.fake import FakeProvider
from harness.coding.session import CodingSession
from harness.coding.settings import Settings
from harness.frontends.settings_page import SettingsPage
from harness.frontends.terminal import PromptBox, TerminalApp
from harness.frontends.transcript import Item, Transcript

FAILURE = ResponseFailed(
    error=ErrorInfo(kind="auth", message="Bad key", retryable=False)
)


class PausingProvider(FakeProvider):
    """Stops after the first piece of each reply until the test opens the gate."""

    def __init__(self, *responses: AssistantMessage | ResponseOutcome) -> None:
        super().__init__(responses)
        self.gate = asyncio.Event()

    @override
    async def stream(self, request: ModelRequest) -> AsyncIterator[ProviderEvent]:
        pieces = 0
        async for event in super().stream(request):
            yield event
            pieces += event.type == "text_delta"
            if pieces == 1:
                await self.gate.wait()


def reply(text: str) -> AssistantMessage:
    return AssistantMessage(
        provider="fake", model="scripted", content=(TextBlock(text=text),)
    )


def create_app(
    provider: FakeProvider,
    *,
    folder: Path = Path("unused"),
    settings_path: Path = Path("unused.json"),
) -> TerminalApp:
    session = CodingSession(folder, settings=Settings(), provider=provider)
    return TerminalApp(session, settings_path)


async def ask(pilot: Pilot[None], text: str) -> None:
    box = pilot.app.query_one(PromptBox)
    box.insert(text)
    await press(pilot, "enter")


async def wait_until(pilot: Pilot[None], check: Callable[[], bool]) -> None:
    # By the clock, because on Windows a pause this short can end at once.
    give_up = monotonic() + 5
    while monotonic() < give_up:
        if check():
            return
        await pilot.pause(0.01)
    raise AssertionError("this never happened")


def shown(app: TerminalApp) -> list[str]:
    """Everything in the conversation, from top to bottom."""
    return [
        widget.source if isinstance(widget, Markdown) else str(widget.content)
        for widget in app._transcript.children
        if isinstance(widget, Markdown | Static)
    ]


def status(app: TerminalApp) -> str:
    return str(app.query_one("#status", Static).content)


def prompts_sent(provider: FakeProvider) -> list[object]:
    """What the user messages were in the last request."""
    return [
        message.content
        for message in provider.requests[-1].messages
        if isinstance(message, UserMessage)
    ]


async def test_a_second_question_includes_the_first() -> None:
    provider = FakeProvider([reply("**One**"), reply("Two")])
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "**One**" in shown(app))
        await wait_until(pilot, lambda: status(app) == "Ready")
        await ask(pilot, "second")
        await wait_until(pilot, lambda: "Two" in shown(app))

        assert shown(app) == ["first", "**One**", "second", "Two"]
    assert len(provider.requests[-1].messages) == 3  # first, One, second


async def test_thinking_and_tools_get_one_line_each(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("a\nb")
    asks_for_tools = AssistantMessage(
        provider="fake",
        model="scripted",
        content=(
            ReasoningBlock(text="Look at it."),
            ToolCallBlock(id="1", name="read", arguments={"path": "a.md"}),
            ToolCallBlock(id="2", name="nope", arguments={}),
        ),
    )
    app = create_app(FakeProvider([asks_for_tools, reply("Done")]), folder=tmp_path)
    async with app.run_test() as pilot:
        await ask(pilot, "go")
        await wait_until(pilot, lambda: "Done" in shown(app))

        assert shown(app)[1:3] == ["Thought: Look at it.", "> read a.md: 2 lines"]
        assert shown(app)[3].startswith("> nope: There is no tool named 'nope'")


async def test_you_can_type_and_send_while_the_agent_works() -> None:
    provider = PausingProvider(reply("One and more"), reply("Two"))
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "second")
        await press(pilot, "d", "r", "a", "f", "t")

        # It waits, and nothing was sent yet.
        assert str(app.query_one("#waiting", Static).content) == "Waiting: second"
        assert len(provider.requests) == 1

        provider.gate.set()
        await wait_until(pilot, lambda: "Two" in shown(app))
        assert prompts_sent(provider) == ["first", "second"]
        assert app.query_one(PromptBox).text == "draft"
        assert not app.query_one("#waiting").display


def waiting(app: TerminalApp) -> list[str]:
    widget = app.query_one("#waiting", Static)
    return str(widget.content).splitlines() if widget.display else []


def on_first(
    monkeypatch: pytest.MonkeyPatch, kind: type, action: Callable[[], None]
) -> None:
    """Do something just before the first event of this kind is drawn."""
    show = Transcript.show
    done = False

    async def act_and_show(transcript: Transcript, event: AgentEvent) -> None:
        nonlocal done
        if isinstance(event, kind) and not done:
            done = True
            action()
        await show(transcript, event)

    monkeypatch.setattr(Transcript, "show", act_and_show)


async def test_enter_steers_and_tab_sends_a_follow_up() -> None:
    provider = PausingProvider(reply("One and more"), reply("Two"), reply("Three"))
    session = CodingSession(Path("unused"), settings=Settings(), provider=provider)
    app = TerminalApp(session, Path("unused.json"))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await press(pilot, "x", "tab")
        await press(pilot, "tab")  # Nothing to send, and the box keeps the focus.
        await ask(pilot, "second")
        assert waiting(app) == ["Waiting: second", "For later: x"]
        assert app.focused is app.query_one(PromptBox)

        provider.gate.set()
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["first", "One and more", "second", "Two", "x", "Three"]
        assert waiting(app) == []
    runs = [r for r in session.trace.records if isinstance(r.event, RunStarted)]
    assert len(runs) == 1


async def test_enter_on_the_empty_box_sends_what_waits_now() -> None:
    provider = PausingProvider(reply("One and more"), reply("Two"))
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "second")
        await press(pilot, "tab")  # Not this one.
        await pilot.pause()
        assert waiting(app) == ["Waiting: second"]

        await press(pilot, "enter")
        await wait_until(pilot, lambda: len(provider.requests) == 2)
        provider.gate.set()
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["first", "One", "second", "Two"]
        assert waiting(app) == []


async def test_tab_works_like_enter_when_the_agent_is_idle() -> None:
    app = create_app(FakeProvider([reply("One")]))
    async with app.run_test() as pilot:
        await press(pilot, "h", "i", "tab")
        await wait_until(pilot, lambda: shown(app) == ["hi", "One"])
        app.query_one(PromptBox).insert("/typo")
        await press(pilot, "tab")
        await wait_until(pilot, lambda: app.query_one(PromptBox).text == "/typo")


async def test_a_message_that_comes_too_late_gets_a_run_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = FakeProvider([reply("One"), reply("Two")])
    session = CodingSession(Path("unused"), settings=Settings(), provider=provider)
    app = TerminalApp(session, Path("unused.json"))
    on_first(monkeypatch, RunFinished, lambda: session.steer("late"))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "Two" in shown(app))

        assert shown(app) == ["first", "One", "late", "Two"]


async def test_stopping_right_after_the_answer_still_returns_what_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = FakeProvider([reply("One"), reply("Two")])
    session = CodingSession(Path("unused"), settings=Settings(), provider=provider)
    app = TerminalApp(session, Path("unused.json"))

    def send_and_stop() -> None:
        session.follow_up("later")
        session.steer("now")
        app.action_stop()

    on_first(monkeypatch, TurnFinished, send_and_stop)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: status(app) == "Ready")
        await wait_until(pilot, lambda: app.query_one(PromptBox).text != "")

        assert app.query_one(PromptBox).text == "now\n\nlater"
        assert len(provider.requests) == 1
        assert waiting(app) == []


async def test_a_failure_returns_what_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = FakeProvider([FAILURE, reply("Two")])
    session = CodingSession(Path("unused"), settings=Settings(), provider=provider)
    app = TerminalApp(session, Path("unused.json"))
    on_first(monkeypatch, TurnFinished, lambda: session.steer("now"))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: app.query_one(PromptBox).text == "now")

        assert len(provider.requests) == 1


async def test_every_message_from_the_user_is_shown_but_no_notes() -> None:
    app = create_app(FakeProvider([]))
    async with app.run_test():
        transcript = app.query_one(Transcript)
        await transcript.show(RunStarted())
        for message in (
            UserMessage(content="first"),
            UserMessage(content="also this"),
            UserMessage(content="[A note]", source="harness"),
        ):
            await transcript.show(MessageAdded(message=message))

        assert shown(app) == ["first", "also this"]


async def test_escape_stops_the_run_and_returns_waiting_messages() -> None:
    provider = PausingProvider(reply("One and more"), reply("Two"))
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "second")
        await press(pilot, "d", "escape")
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["first", "One", "Stopped."]
        assert app.query_one(PromptBox).text == "second\n\nd"

        # The conversation goes on, and the model learns that it was stopped.
        provider.gate.set()
        await press(pilot, "enter")
        await wait_until(pilot, lambda: "Two" in shown(app))
        assert prompts_sent(provider) == [
            "first",
            "[The user stopped this run.]",
            "second\n\nd",
        ]


async def test_ctrl_c_stops_the_run_and_a_second_one_leaves() -> None:
    app = create_app(PausingProvider(reply("Long answer")))
    async with app.run_test() as pilot:
        await ask(pilot, "go")
        await wait_until(pilot, lambda: len(shown(app)) == 2)

        await press(pilot, "ctrl+c")
        await wait_until(pilot, lambda: status(app) == "Ready")
        assert app.is_running

        await press(pilot, "ctrl+c")
        await wait_until(pilot, lambda: not app.is_running)


async def test_ctrl_c_clears_the_box_and_a_late_second_one_does_not_leave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100.0
    monkeypatch.setattr(harness.frontends.terminal, "monotonic", lambda: now)
    app = create_app(FakeProvider([]))
    async with app.run_test() as pilot:
        box = app.query_one(PromptBox)
        box.insert("draft")
        await press(pilot, "ctrl+c")
        assert box.text == ""

        now += 3
        await press(pilot, "ctrl+c")
        await pilot.pause()
        assert app.is_running


async def test_ctrl_c_copies_selected_text() -> None:
    app = create_app(FakeProvider([]))
    async with app.run_test() as pilot:
        box = app.query_one(PromptBox)
        box.insert("draft")
        box.select_all()
        await press(pilot, "ctrl+c", "ctrl+c")

        assert (app.clipboard, box.text, app.is_running) == ("draft", "draft", True)


async def test_stopping_before_the_run_has_begun() -> None:
    app = create_app(FakeProvider([reply("One")]))
    async with app.run_test() as pilot:
        # Nothing is awaited in between, so the worker has not started yet.
        app._start("first")
        app.action_stop()
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["first", "Stopped."]


async def test_a_failure_is_explained_and_the_conversation_goes_on() -> None:
    app = create_app(FakeProvider([FAILURE, reply("Two")]))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: status(app) == "Ready")
        assert shown(app)[1].startswith("Error (auth): Bad key\nCheck the API key")

        await ask(pilot, "again")
        await wait_until(pilot, lambda: "Two" in shown(app))


async def test_control_characters_and_markup_are_not_obeyed() -> None:
    app = create_app(FakeProvider([reply("a\x1b]0;evil\x07b")]))
    async with app.run_test() as pilot:
        await ask(pilot, "[red]hello")
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["[red]hello", "a]0;evilb"]


async def test_leaving_stops_the_run_first() -> None:
    app = create_app(PausingProvider(reply("One and more")))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await press(pilot, "ctrl+q")
        await wait_until(pilot, lambda: not app.is_running)

    last = app._session.trace.records[-1].event
    assert last.type == "run_finished" and last.reason == "cancelled"
    assert app.return_code == 0


async def test_new_lines_and_mistyped_commands() -> None:
    provider = FakeProvider([reply("One")])
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "/setings")
        assert provider.requests == []
        assert app.query_one(PromptBox).text == "/setings"

        app.query_one(PromptBox).clear()
        await press(pilot, "a", "ctrl+j", "b", "enter")
        await wait_until(pilot, lambda: "One" in shown(app))
        assert prompts_sent(provider) == ["a\nb"]


async def test_the_settings_open_during_a_run(tmp_path: Path) -> None:
    provider = PausingProvider(reply("One and more"))
    app = create_app(provider, settings_path=tmp_path / "settings.json")
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "/settings")
        await wait_until(pilot, lambda: isinstance(app.screen, SettingsPage))
        provider.gate.set()
        await wait_until(pilot, lambda: "One and more" in shown(app))

        await press(pilot, "escape")
        await wait_until(pilot, lambda: not isinstance(app.screen, SettingsPage))


async def test_leaving_and_stopping_work_while_the_settings_are_open(
    tmp_path: Path,
) -> None:
    app = create_app(
        PausingProvider(reply("One and more")), settings_path=tmp_path / "settings.json"
    )
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "/settings")
        await wait_until(pilot, lambda: isinstance(app.screen, SettingsPage))
        await press(pilot, "ctrl+c")
        await wait_until(pilot, lambda: "Stopped." in shown(app))
        assert app.is_running

        await press(pilot, "ctrl+q")
        await wait_until(pilot, lambda: not app.is_running)


async def test_ctrl_c_on_the_settings_page_keeps_the_draft(tmp_path: Path) -> None:
    app = create_app(FakeProvider([]), settings_path=tmp_path / "settings.json")
    async with app.run_test() as pilot:
        app._box.insert("draft")
        app._open_settings()
        await wait_until(pilot, lambda: isinstance(app.screen, SettingsPage))
        await press(pilot, "ctrl+c")
        assert app._box.text == "draft"

        await press(pilot, "ctrl+c")
        await wait_until(pilot, lambda: not app.is_running)


async def test_the_status_says_stopping_until_the_run_ends_and_not_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statuses: list[str] = []
    provider = PausingProvider(reply("One and more"), reply("Two and more"))
    app = create_app(provider)
    show = Transcript.show

    async def show_and_note(transcript: Transcript, event: AgentEvent) -> None:
        statuses.append(status(app))
        await show(transcript, event)

    monkeypatch.setattr(Transcript, "show", show_and_note)
    async with app.run_test() as pilot:
        app._start("first")
        app.action_stop()  # Before the first event, so each one comes after it.
        await wait_until(pilot, lambda: status(app) == "Ready")
        assert set(statuses) == {"Stopping..."}

        await ask(pilot, "second")
        await wait_until(pilot, lambda: status(app) == "Writing...")
        provider.gate.set()
        await wait_until(pilot, lambda: status(app) == "Ready")


async def test_a_message_stops_waiting_when_the_run_takes_it() -> None:
    provider = PausingProvider(reply("One and more"), reply("Two and more"))
    app = create_app(provider)
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await ask(pilot, "second")
        assert waiting(app) == ["Waiting: second"]
        provider.gate.set()
        provider.gate = asyncio.Event()  # The next reply pauses too.
        await wait_until(pilot, lambda: "Two" in shown(app))
        assert waiting(app) == []


async def test_it_follows_the_bottom_unless_you_scroll_up() -> None:
    long = "\n\n".join(f"Paragraph {number}" for number in range(40))
    provider = PausingProvider(reply("short"), reply(long), reply(long))
    provider.gate.set()
    app = create_app(provider)
    transcript = app._transcript
    async with app.run_test(size=(80, 24)) as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: status(app) == "Ready")
        assert transcript.scroll_y == 0  # Too little to scroll, so it is at the top.

        await ask(pilot, "second")
        await wait_until(pilot, lambda: status(app) == "Ready")
        await pilot.pause()
        assert transcript.scroll_y == transcript.max_scroll_y > 0

        await press(pilot, "pageup")
        await pilot.pause()
        assert transcript.scroll_y < transcript.max_scroll_y

        await ask(pilot, "third")
        await wait_until(pilot, lambda: status(app) == "Ready")
        await pilot.pause()
        assert transcript.scroll_y == transcript.max_scroll_y


async def test_nothing_typed_right_after_enter_is_lost() -> None:
    app = create_app(FakeProvider([reply("One")]))
    async with app.run_test() as pilot:
        box = app.query_one(PromptBox)
        box.insert("first")
        # Both keys are waiting before the app gets to handle the first.
        box.post_message(Key("enter", None))
        box.post_message(Key("d", "d"))
        await wait_until(pilot, lambda: "One" in shown(app))

        assert box.text == "d"


async def test_a_long_conversation_only_has_widgets_for_the_newest_part() -> None:
    app = create_app(FakeProvider([]))
    transcript = app._transcript
    async with app.run_test(size=(80, 24)) as pilot:
        for number in range(60):
            await transcript.add(Item("user", f"line {number}"))
            await pilot.pause(0)
        assert len(transcript.items) == 60
        # Enough for three screens of about 19 rows. Each item has two rows.
        assert 25 < len(transcript.children) < 40
        assert shown(app)[-1] == "line 59"

        # Scrolling to the top brings earlier ones back, and what you see stays put.
        oldest = transcript.children[0]
        transcript.scroll_home(animate=False)
        await wait_until(pilot, lambda: transcript.children[0] is not oldest)
        await wait_until(pilot, lambda: not transcript._loading)
        await pilot.pause()
        assert oldest.region.y == transcript.region.y + 1  # Its margin is above it.

        # Going on reaches the very first one.
        for _ in range(60):
            if shown(app)[0] == "line 0":
                break
            await press(pilot, "pageup")
            await pilot.pause(0.01)
        assert shown(app) == [f"line {number}" for number in range(60)]

        # Back at the bottom, the next message removes them again.
        transcript.scroll_end(animate=False)
        await pilot.pause()
        await transcript.add(Item("user", "line 60"))
        assert 25 < len(transcript.children) < 40


async def test_fast_replies_are_drawn_a_few_times_a_second(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draws = 0
    append = Markdown.append

    def counting_append(widget: Markdown, text: str) -> AwaitComplete:
        nonlocal draws
        draws += 1
        return append(widget, text)

    monkeypatch.setattr(Markdown, "append", counting_append)
    text = "word " * 500 + "end"
    app = create_app(FakeProvider([reply(text)]))
    async with app.run_test() as pilot:
        await ask(pilot, "go")
        await wait_until(pilot, lambda: status(app) == "Ready")

        assert shown(app) == ["go", text]
        assert app._transcript.items[-1].text == text
    assert draws < 50  # and not one for each of the 501 pieces


async def test_leaving_twice_leaves_at_once() -> None:
    app = create_app(PausingProvider(reply("One and more")))
    async with app.run_test() as pilot:
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))
        await press(pilot, "ctrl+q", "ctrl+q")
        await wait_until(pilot, lambda: not app.is_running)
    assert app.return_code == 0


async def test_a_tiny_terminal_is_no_crash() -> None:
    app = create_app(FakeProvider([reply("One")]))
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.resize_terminal(3, 4)
        await ask(pilot, "first")
        await wait_until(pilot, lambda: "One" in shown(app))

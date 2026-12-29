from textual.events import Key
from textual.pilot import Pilot


async def press(pilot: Pilot[None], *keys: str) -> None:
    """Like `pilot.press`, which also waits 100 ms or more for the CPU to be idle."""
    for key in keys:
        pilot.app.post_message(Key(key, key if len(key) == 1 else None))
        for _ in range(3):  # From the app to the focused widget, and back.
            await pilot.pause(0)

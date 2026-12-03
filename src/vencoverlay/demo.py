"""Offline, deterministic demonstration of the real overlay message flow."""

from base64 import b64decode
from collections.abc import Callable
from dataclasses import replace
from time import monotonic

from vencoverlay.overlay_state import OverlayState
from vencoverlay.protocol import (
    Channel,
    Message,
    Participant,
    StateMessage,
    StreamState,
    ToastMessage,
    VideoFrameMessage,
)

CYCLE_SECONDS = 36
FRAME_WIDTH = 160
FRAME_HEIGHT = 90
FRAME_RATE = 5
CHROMA_SIZE = FRAME_WIDTH * FRAME_HEIGHT // 4
CHANNEL = Channel("demo", "Lounge", "VencOverlay Demo", None)
AVATAR_URL = "demo:avatar"

# Embedded PNG avatar; demo mode needs no network or assets.
AVATAR = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAIAAAAlC+aJAAABPElEQVR4nO2ZMQ7CMAxFW8TZ2Jk4BQsHYeEScEsG"
    "JIRakjr+P7WT+I1IOP/VTkvKfD49p5Y5WAdACQFrQsCaY6W698dl/eHt+qIvNHNvo39zryGa0ASE0X+haHD2gCK9"
    "+lsLCAJIDtwBFcATgBUgAcoMgHX0Aqz0YLXmH2RKAe7lR2qO2gE/aARqzI+68pAdcEUIWBMC1mgEapwM1ZWH7IAr"
    "lAI1pkhXc9QOTOwmqKtBHWA5IHXQEcIdwAqEPYAkwP05m1iXgzKBA78bpZ/LdFbFAvXOk1+KTMr2wA7pS1eRdmCf"
    "6AskrRB1wCS9cN1tAav0wtV7/zFne/klGXICHtJ/yCTpfYT8kxTwMz8fUnn67UArhIA1IWBNCFgTAtYkBer9i6Ej"
    "laffDrRCTsDPFGWSbHTAg0M+Q/Mj9AYw0GMFluCyyQAAAABJRU5ErkJggg=="
)

FRAMES = tuple(
    (bytes([40]) * offset + bytes([210]) * 40 + bytes([80]) * (FRAME_WIDTH - offset - 40))
    * FRAME_HEIGHT
    + bytes([100]) * CHROMA_SIZE
    + bytes([160]) * CHROMA_SIZE
    for offset in (0, 30, 60, 90, 120, 90, 60, 30)
)


def demo_avatar(url: str) -> bytes:
    """Return local synthetic data only, never perform a network request."""
    if url != AVATAR_URL:
        raise ValueError("Unknown demo avatar")
    return AVATAR


class DemoFeed:
    """Produce snapshots, join/leave events and synthetic video on the owner thread."""

    def __init__(self, *, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self._previous: StateMessage | None = None
        self._last_frame = -1
        self._preferences = OverlayState().preferences

    def messages(self) -> tuple[Message | VideoFrameMessage, ...]:
        elapsed = max(0.0, self._clock() - self._started)
        second = int(elapsed) % CYCLE_SECONDS
        active = 4 <= second < 32
        phase = (second - 4) % 14
        style = "discord" if second < 18 else "mac"
        preferences = replace(self._preferences, style=style)
        users: tuple[Participant, ...] = ()
        if active:
            speaker = (phase // 2) % 3
            users = (
                Participant(
                    "a",
                    "Alex",
                    AVATAR_URL,
                    True,
                    speaker == 0,
                    False,
                    False,
                    False,
                    False,
                ),
                Participant(
                    "b",
                    "Blake",
                    None,
                    False,
                    speaker == 1,
                    False,
                    False,
                    False,
                    True,
                ),
                Participant(
                    "c",
                    "Casey",
                    None,
                    False,
                    False,
                    True,
                    False,
                    False,
                    False,
                ),
                Participant(
                    "d",
                    "Drew",
                    None,
                    False,
                    False,
                    True,
                    True,
                    False,
                    False,
                ),
            )
            if 4 <= phase < 10:
                users += (
                    Participant(
                        "e",
                        "Ellis",
                        None,
                        False,
                        speaker == 2,
                        False,
                        False,
                        False,
                        False,
                    ),
                )
        snapshot = StateMessage(
            CHANNEL if active else None,
            users,
            preferences,
            StreamState("stream:demo:b", "b") if active else None,
        )
        messages: list[Message | VideoFrameMessage] = []
        previous = self._previous
        if previous != snapshot:
            messages.append(snapshot)
            if active and previous is not None and previous.channel == CHANNEL:
                old_ids = {user.id for user in previous.users}
                new_ids = {user.id for user in users}
                for user in users:
                    if user.id not in old_ids:
                        messages.append(ToastMessage("join", f"{user.name} joined", user.avatar))
                for user in previous.users:
                    if user.id not in new_ids:
                        messages.append(ToastMessage("leave", f"{user.name} left", user.avatar))
            self._previous = snapshot
        frame_index = int(elapsed * FRAME_RATE)
        if active and frame_index != self._last_frame:
            messages.append(
                VideoFrameMessage(
                    "stream:demo:b", FRAME_WIDTH, FRAME_HEIGHT, FRAMES[frame_index % len(FRAMES)]
                )
            )
            self._last_frame = frame_index
        return tuple(messages)

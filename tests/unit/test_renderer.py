"""Renderer contract tests and native off-screen smoke tests (no GTK window)."""

import base64
import importlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Protocol, cast
from unittest.mock import Mock, patch

import pytest

from vencoverlay.config import Configuration
from vencoverlay.image_decode import GdkPixbufDecoder, Pixbuf
from vencoverlay.overlay_state import OverlayState
from vencoverlay.protocol import (
    Channel,
    Participant,
    SpeakingMessage,
    StateMessage,
    StreamState,
    ToastMessage,
)
from vencoverlay.renderer import (
    CairoContext,
    DrawingAPI,
    OverlayRenderer,
    block_origin,
    frame_ratio,
    hex_rgb,
    initials,
    name_color,
)


@dataclass(frozen=True)
class Image:
    width: int = 128
    height: int = 128

    def get_width(self) -> int:
        return self.width

    def get_height(self) -> int:
        return self.height


def sample_state(style: str = "discord", names: str = "always") -> OverlayState:
    state = OverlayState(clock=lambda: 1.0)
    preferences = replace(state.preferences, style=style, show_names=names)
    users = (
        Participant("a", "Alice Example", "avatar", False, True, False, False, False, True),
        Participant("b", "Bob Example", None, False, False, True, False, False, False),
        Participant("c", "Carol Example", None, False, False, False, True, False, False),
    )
    state.apply(StateMessage(Channel("voice", "Lounge", None, None), users, preferences))
    for person in state.people.values():
        person.alpha = 1.0
        person.glow = float(person.data.speaking)
    state.apply(ToastMessage("join", "Someone Example joined", None))
    state.apply(ToastMessage("leave", "Someone Example left", None))
    return state


class RecordingLayout:
    def __init__(self) -> None:
        self.text = ""

    def set_font_description(self, _description: object) -> None:
        pass

    def set_text(self, text: str, _length: int) -> None:
        self.text = text

    def set_ellipsize(self, _mode: object) -> None:
        pass

    def set_width(self, _width: int) -> None:
        pass

    def get_pixel_size(self) -> tuple[int, int]:
        return 40, 14


class RecordingText:
    """Deterministic text metrics and a record of actual text submitted for painting."""

    def __init__(self) -> None:
        self.drawn: list[str] = []

    def create_layout(self, _cr: CairoContext) -> RecordingLayout:
        return RecordingLayout()

    def show_layout(self, _cr: CairoContext, layout: RecordingLayout) -> None:
        self.drawn.append(layout.text)


def fake_drawing(text: RecordingText) -> DrawingAPI:
    return cast(
        DrawingAPI,
        SimpleNamespace(
            cairo=Mock(),
            pango=SimpleNamespace(
                SCALE=1024,
                Weight=Mock(),
                EllipsizeMode=Mock(),
                FontDescription=Mock(),
            ),
            pangocairo=text,
            gdk=Mock(),
        ),
    )


@pytest.mark.parametrize(
    ("position", "expected"),
    [
        ("top-left", (24, 24)),
        ("top-right", (776, 24)),
        ("middle-left", (24, 250)),
        ("middle-right", (776, 250)),
        ("bottom-left", (24, 476)),
        ("bottom-right", (776, 476)),
    ],
)
def test_block_origin(position: str, expected: tuple[int, int]) -> None:
    assert block_origin(position, 1000, 600, 200, 100, 24) == expected
    assert block_origin(position, 1000, 600, 200, 800, 24)[1] == 24


def test_avatar_helpers() -> None:
    assert initials("Alice Example Smith") == "AE"
    assert initials("  ") == "?"
    assert initials("Alice") == "A"
    assert hex_rgb("#ff8000") == (1, 128 / 255, 0)
    assert name_color("Alice") == name_color("Alice")
    assert all(0 <= value <= 1 for value in name_color("Alice"))
    assert name_color("Alice") != name_color("Bob")


def test_frame_ratio() -> None:
    assert frame_ratio(Image(320, 180)) == 9 / 16
    assert frame_ratio(Image(100, 200)) == 2


def test_hidden_renderer_only_clears() -> None:
    state = sample_state()
    state.toggle()
    text = RecordingText()
    native = fake_drawing(text)
    paint = Mock()
    context = Mock(spec=CairoContext, paint=paint)
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, lambda _: None, native=native
    )
    renderer.draw(cast(CairoContext, context), 1000, 800)
    paint.assert_called_once_with()
    assert text.drawn == []
    state.disconnect()
    renderer.draw(cast(CairoContext, context), 1000, 800)
    assert paint.call_count == 2
    assert text.drawn == []


@pytest.mark.parametrize("style", ["discord", "mac"])
def test_styles_render_typed_state(style: str) -> None:
    state = sample_state(style)
    text = RecordingText()
    native = fake_drawing(text)
    requested: list[str] = []

    def frame(uid: str) -> Pixbuf | None:
        requested.append(uid)
        return Image(320, 180) if uid == "a" else None

    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda url: Image() if url else None,
        frame,
        clock=lambda: 2.0,
        native=native,
    )
    renderer.draw(cast(CairoContext, Mock(spec=CairoContext)), 1200, 1000)
    assert not requested
    assert {"Alice Example", "Bob Example", "Carol Example", "LIVE"} <= set(text.drawn)
    assert {"Someone Example", "Joined voice channel", "Left voice channel"} <= set(text.drawn)
    assert "Someone Example joined" not in text.drawn
    assert "Someone Example left" not in text.drawn
    assert ("Lounge" in text.drawn) == (style == "mac")
    assert renderer.needs_continuous_redraw == (style == "mac")


def test_mac_participant_name_weight_and_opacity_during_speech() -> None:
    state = sample_state("mac")
    native = fake_drawing(RecordingText())
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, lambda _: None, native=native
    )
    context_mock = Mock(spec=CairoContext)
    context = cast(CairoContext, context_mock)
    person = state.people["a"]
    painted = Mock()

    def record_name(_cr: CairoContext, layout: RecordingLayout) -> None:
        if layout.text == person.data.name:
            painted(*context_mock.set_source_rgba.call_args.args)

    with (
        patch.object(renderer, "layout_text", wraps=renderer.layout_text) as layout_text,
        patch.object(native.pangocairo, "show_layout", side_effect=record_name),
    ):
        for speaking, glow, alpha, deaf, expected in (
            (False, 0.0, 1.0, False, 0.5),
            (True, 0.5, 1.0, False, 0.75),
            (True, 1.0, 1.0, False, 1.0),
            (False, 0.5, 1.0, False, 0.75),
            (False, 0.0, 1.0, False, 0.5),
            (False, 0.0, 1.0, True, 0.5),
            (True, 1.0, 0.5, False, 0.5),
        ):
            person.data = replace(person.data, speaking=speaking, deaf=deaf)
            person.glow = glow
            person.alpha = alpha
            layout_text.reset_mock()
            painted.reset_mock()
            renderer.draw(context, 1200, 1000)
            layout_text.assert_any_call(context, person.data.name, 13.5, native.pango.Weight.NORMAL)
            painted.assert_called_once_with(1, 1, 1, expected)


@pytest.mark.parametrize("names", ["always", "speaking", "never"])
def test_discord_name_preferences(names: str) -> None:
    state = sample_state(names=names)
    text = RecordingText()
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, lambda _: None, native=fake_drawing(text)
    )
    renderer.draw(cast(CairoContext, Mock(spec=CairoContext)), 1200, 1000)
    assert ("Alice Example" in text.drawn) == (names != "never")
    assert ("Bob Example" in text.drawn) == (names == "always")
    assert ("Carol Example" in text.drawn) == (names == "always")


def test_participant_selection_respects_animation() -> None:
    state = sample_state("mac")
    state.people["a"].alpha = 0.0
    state.apply(
        StateMessage(
            state.channel,
            tuple(state.people[uid].data for uid in ("c", "b", "a")),
            state.preferences,
        )
    )
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, lambda _: None, native=fake_drawing(RecordingText())
    )
    people = renderer.participants()
    assert [p.data.id for p in people] == ["c", "b"]
    state.toggle()
    assert not renderer.needs_continuous_redraw


class Surface(Protocol):
    def flush(self) -> None: ...
    def get_data(self) -> memoryview: ...


class CairoModule(Protocol):
    FORMAT_ARGB32: object
    ImageSurface: Callable[[object, int, int], Surface]
    Context: Callable[[Surface], CairoContext]


@pytest.mark.parametrize("style", ["discord", "mac"])
def test_native_offscreen_rendering(style: str) -> None:
    pytest.importorskip("gi")
    pytest.importorskip("cairo")
    native = DrawingAPI.load()
    cairo = cast(CairoModule, importlib.import_module("cairo"))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1200, 1000)
    context = cairo.Context(surface)
    state = sample_state(style)
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhV"
        "AAAAAElFTkSuQmCC"
    )
    image = GdkPixbufDecoder().decode(png, max_dimension=128)
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda url: image if url else None,
        lambda uid: image if uid == "a" else None,
        clock=lambda: 2.0,
        native=native,
    )
    renderer.draw(context, 1200, 1000)
    surface.flush()
    assert any(surface.get_data())
    state.toggle()
    renderer.draw(context, 1200, 1000)
    surface.flush()
    assert not any(surface.get_data())


def test_screen_share_draws_only_selected_stream() -> None:
    state = sample_state()
    state.stream = StreamState("stream:a:43", "a")
    requested: list[str] = []

    def frame(uid: str) -> Pixbuf | None:
        requested.append(uid)
        return Image(640, 360) if uid == "stream:a:43" else None

    text = RecordingText()
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, frame, native=fake_drawing(text)
    )
    renderer.draw(cast(CairoContext, Mock(spec=CairoContext)), 1200, 1000)
    assert requested == ["stream:a:43"]
    assert "Alice Example" in text.drawn
    assert "Alice Example · LIVE" not in text.drawn
    state.stream = None
    requested.clear()
    renderer.draw(cast(CairoContext, Mock(spec=CairoContext)), 1200, 1000)
    assert not requested


@pytest.mark.parametrize(
    ("position", "tile_width", "expected"),
    [
        ("top-left", 240, (24, 24, 240, 135)),
        ("top-right", 320, (856, 24, 320, 180)),
        ("middle-left", 480, (24, 365, 480, 270)),
        ("middle-right", 640, (536, 320, 640, 360)),
        ("bottom-left", 640, (24, 616, 640, 360)),
        ("bottom-right", 640, (536, 616, 640, 360)),
    ],
)
def test_screen_share_position_and_width(
    position: str, tile_width: int, expected: tuple[int, int, int, int]
) -> None:
    state = sample_state()
    state.stream = StreamState("stream:a:43", "a")
    state.preferences = replace(
        state.preferences,
        position="top-left",
        stream_position=position,
        stream_width=tile_width,
        scale=1.0,
    )
    renderer = OverlayRenderer(
        Configuration(margin=24),
        state,
        lambda _: None,
        lambda _: Image(640, 360),
        native=fake_drawing(RecordingText()),
    )
    with patch.object(renderer, "draw_stream_shadow") as draw_stream_shadow:
        renderer.draw_stream(cast(CairoContext, Mock(spec=CairoContext)), 1200, 1000)
        draw_stream_shadow.assert_called_once()
        assert draw_stream_shadow.call_args.args[1:5] == expected


POSITIONS = ("top-left", "top-right", "middle-left", "middle-right", "bottom-left", "bottom-right")


@pytest.mark.parametrize("style", ["discord", "mac"])
@pytest.mark.parametrize("voice_position", POSITIONS)
@pytest.mark.parametrize("stream_position", POSITIONS)
@pytest.mark.parametrize("list_position", ["above", "below"])
def test_stream_and_voice_layout(
    style: str, voice_position: str, stream_position: str, list_position: str
) -> None:
    state = sample_state(style)
    state.toasts.clear()
    state.preferences = replace(
        state.preferences,
        position=voice_position,
        stream_position=stream_position,
        stream_list_position=list_position,
    )
    renderer = OverlayRenderer(
        Configuration(margin=24),
        state,
        lambda _: None,
        lambda _: Image(640, 360),
        native=fake_drawing(RecordingText()),
    )
    context = cast(CairoContext, Mock(spec=CairoContext))
    with (
        patch.object(renderer, "draw_avatar") as avatar,
        patch.object(renderer, "draw_stream_shadow") as cam,
    ):
        renderer.draw(context, 1200, 1000)
        baseline = avatar.call_args_list.copy()
        avatar.reset_mock()
        state.stream = StreamState("stream:a:43", "a")
        renderer.draw(context, 1200, 1000)
        x, y, w, h = cam.call_args.args[1:5]
        assert renderer.video_geometry(1200, 1000) == tuple(round(v) for v in (x, y, w, h))
        assert (w, h) == (320, 180)
        if voice_position != stream_position:
            assert avatar.call_args_list == baseline
            assert (x, y) == block_origin(stream_position, 1200, 1000, w, h, 24)
        else:
            for call in avatar.call_args_list:
                cy, radius = call.args[3:5]
                if list_position == "above":
                    assert cy + radius < y
                else:
                    assert cy - radius > y + h
            assert x == block_origin(stream_position, 1200, 1000, w, h, 24)[0]
        state.stream = None
        avatar.reset_mock()
        renderer.draw(context, 1200, 1000)
        assert avatar.call_args_list == baseline


@pytest.mark.parametrize("style", ["discord", "mac"])
def test_stream_opacity_does_not_change_label(style: str) -> None:
    state = sample_state(style)
    state.preferences = replace(state.preferences, stream_opacity=0.4)
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda _: None,
        lambda _: None,
        native=fake_drawing(RecordingText()),
    )
    context = Mock(spec=CairoContext)
    person = state.people["a"]
    renderer.draw_stream_decoration(
        context, person, 24, 24, 320, 180, 1, label="Alice", label_alpha=1.0
    )
    context.paint_with_alpha.assert_not_called()
    context.set_source_rgba.assert_any_call(0, 0, 0, 0.4)
    radius = 7 if style == "discord" else 15
    assert [call.args[2] for call in context.arc.call_args_list[-4:]] == [radius] * 4


@pytest.mark.parametrize("style", ["discord", "mac"])
def test_shared_anchor_clips_oversized_voice_block(style: str) -> None:
    state = sample_state(style)
    state.toasts.clear()
    state.stream = StreamState("stream:a:43", "a")
    state.preferences = replace(
        state.preferences,
        position="bottom-left",
        stream_position="bottom-left",
        stream_list_position="above",
        stream_width=320,
    )
    renderer = OverlayRenderer(
        Configuration(margin=24),
        state,
        lambda _: None,
        lambda _: Image(640, 360),
        native=fake_drawing(RecordingText()),
    )
    context = Mock(spec=CairoContext)
    with patch.object(renderer, "draw_stream_shadow") as cam:
        renderer.draw(context, 1200, 300)
        assert cam.call_args.args[1:5] == (24, 96, 320, 180)
        context.rectangle.assert_any_call(0, 24, 1200, 60)
        assert context.clip.called


@pytest.mark.parametrize("style", ["discord", "mac"])
@pytest.mark.parametrize("position", POSITIONS)
@pytest.mark.parametrize("list_position", ["above", "below"])
def test_shared_anchor_follows_speaker_animation(
    style: str, position: str, list_position: str
) -> None:
    now = 0.0
    state = OverlayState(clock=lambda: now)
    preferences = replace(
        state.preferences,
        style=style,
        position=position,
        stream_position=position,
        stream_list_position=list_position,
        only_speaking=True,
    )
    users = (
        Participant("a", "Alice", None, False, False, False, False, False, True),
        Participant("b", "Bob", None, False, False, False, False, False, False),
    )
    stream = StreamState("stream:a:43", "a")
    state.apply(StateMessage(Channel("voice", "Lounge", None, None), users, preferences, stream))
    renderer = OverlayRenderer(
        Configuration(margin=24),
        state,
        lambda _: None,
        lambda uid: Image(640, 360) if uid == stream.id else None,
        clock=lambda: now,
        native=fake_drawing(RecordingText()),
    )
    context = Mock(spec=CairoContext)

    def check_layout() -> float:
        alphas = [p.alpha for p in state.people.values() if p.alpha > 0.01]
        list_h = sum(alphas) * (48 if style == "mac" else 40)
        if style == "mac":
            list_h += 40 * max(alphas, default=0.0)
        gap = min(12, list_h)
        total = 180 + gap + list_h
        _, start = block_origin(position, 1200, 1000, 320, total, 24)
        expected_y = start + (list_h + gap if list_position == "above" else 0)
        context.reset_mock()
        with patch.object(renderer, "draw_stream_shadow") as cam:
            renderer.draw(context, 1200, 1000)
            cam.assert_called_once()
            assert cam.call_args.args[2] == pytest.approx(expected_y)
        expected_scales = [alpha for alpha in alphas if alpha < 1.0]
        if style == "mac" and alphas and max(alphas) < 1.0:
            expected_scales.insert(0, max(alphas))
        assert [call.args for call in context.scale.call_args_list] == [
            (alpha, alpha) for alpha in expected_scales
        ]
        context.rectangle.assert_not_called()
        assert context.save.call_count == context.restore.call_count
        return expected_y

    empty_y = check_layout()
    state.apply(SpeakingMessage("a", True))
    now = 0.05
    assert state.tick()
    assert state.people["a"].alpha == pytest.approx(0.4)
    first_y = check_layout()
    state.apply(SpeakingMessage("b", True))
    now = 0.1
    assert state.tick()
    second_y = check_layout()
    if (
        position.startswith("middle")
        or (position.startswith("top") and list_position == "above")
        or (position.startswith("bottom") and list_position == "below")
    ):
        assert first_y != empty_y
        assert second_y != first_y
    else:
        assert first_y == second_y == empty_y

    state.apply(SpeakingMessage("a", False))
    state.apply(SpeakingMessage("b", False))
    now = 0.15
    assert state.tick()
    assert state.people["a"].alpha > 0.64
    check_layout()
    now = 2.0
    assert state.tick()
    fading_y = check_layout()
    for _ in range(30):
        now += 0.05
        state.tick()
        check_layout()
    assert all(p.alpha == 0 for p in state.people.values())
    assert check_layout() == empty_y
    if second_y != empty_y:
        assert fading_y != second_y

    state.apply(SpeakingMessage("a", True))
    now += 0.05
    state.tick()
    check_layout()
    state.apply(StateMessage(state.channel, users, preferences))
    with patch.object(renderer, "draw_stream_shadow") as cam:
        renderer.draw(context, 1200, 1000)
        cam.assert_not_called()


@pytest.mark.parametrize("style", ["discord", "mac"])
def test_stream_label_fades_and_restarts(style: str) -> None:
    now = 10.0
    state = sample_state(style)
    state.stream = StreamState("stream:a:43", "a")
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda _: None,
        lambda _: Image(640, 360),
        clock=lambda: now,
        native=fake_drawing(RecordingText()),
    )
    context = Mock(spec=CairoContext)
    with patch.object(renderer, "draw_stream_decoration") as cam:
        for elapsed, alpha in [(0, 1.0), (7.5, 0.5), (15, 0.0), (30, 0.0)]:
            now = 10.0 + elapsed
            renderer.update_video_label()
            renderer.draw_video_decoration(context, 320, 180)
            assert cam.call_args.kwargs["label_alpha"] == alpha
        state.stream = None
        renderer.update_video_label()
        renderer.draw_video_decoration(context, 320, 180)
        state.stream = StreamState("stream:a:43", "a")
        renderer.update_video_label()
        renderer.draw_video_decoration(context, 320, 180)
        assert cam.call_args.kwargs["label_alpha"] == 1.0
        state.stream = StreamState("stream:a:44", "a")
        now += 30
        renderer.update_video_label()
        renderer.draw_video_decoration(context, 320, 180)
        assert cam.call_args.kwargs["label_alpha"] == 1.0


@pytest.mark.parametrize("alpha", [0.0, 0.5, 1.0])
def test_stream_label_fade_does_not_fade_video(alpha: float) -> None:
    state = sample_state()
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda _: None,
        lambda _: None,
        native=fake_drawing(RecordingText()),
    )
    context = Mock(spec=CairoContext)
    renderer.draw_stream_decoration(
        context,
        state.people["a"],
        24,
        24,
        320,
        180,
        1,
        label="Alice",
        label_alpha=alpha,
    )
    context.paint_with_alpha.assert_not_called()
    if alpha:
        context.set_source_rgba.assert_any_call(0, 0, 0, 0.4 * alpha)
        context.set_source_rgba.assert_any_call(1, 1, 1, alpha)
    else:
        assert not any(
            call.args == (1, 1, 1, 0.0) for call in context.set_source_rgba.call_args_list
        )

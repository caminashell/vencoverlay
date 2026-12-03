"""Opt-in native GTK smoke test in an isolated process."""

import importlib
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from time import monotonic, sleep
from typing import Protocol, cast

import pytest

from vencoverlay.backend import configure_backend, select_backend
from vencoverlay.config import Configuration
from vencoverlay.demo import AVATAR_URL, DemoFeed, demo_avatar
from vencoverlay.image_decode import GdkPixbufDecoder, avatar_decoder
from vencoverlay.overlay_state import OverlayState
from vencoverlay.protocol import StateMessage, VideoFrameMessage, video_frame_size
from vencoverlay.renderer import CairoContext, OverlayRenderer
from vencoverlay.video import GpuVideo
from vencoverlay.window import GtkWindowSurface, WindowController


class GI(Protocol):
    def require_version(self, namespace: str, version: str) -> None: ...
    def require_foreign(self, namespace: str) -> None: ...


class Gtk(Protocol):
    def init_check(self, argv: list[str] | None) -> tuple[bool, list[str]]: ...
    def events_pending(self) -> bool: ...
    def main_iteration_do(self, blocking: bool) -> bool: ...


class Allocation(Protocol):
    width: int
    height: int


class Widget(Protocol):
    def get_allocation(self) -> Allocation: ...
    def translate_coordinates(
        self, dest_widget: "Widget", src_x: int, src_y: int
    ) -> tuple[int, int] | None: ...
    def get_mapped(self) -> bool: ...
    def get_visible(self) -> bool: ...
    def get_app_paintable(self) -> bool: ...
    def get_accept_focus(self) -> bool: ...
    def get_focus_on_map(self) -> bool: ...
    def get_visual(self) -> object: ...


class Container(Widget, Protocol):
    def get_child(self) -> Widget: ...
    def get_children(self) -> list[Widget]: ...


def wait_for(gtk: Gtk, condition: Callable[[], bool]) -> None:
    deadline = monotonic() + 3.0
    while monotonic() < deadline:
        for _ in range(100):
            if not gtk.events_pending():
                break
            gtk.main_iteration_do(False)
        if condition():
            return
        sleep(0.01)
    raise AssertionError("GTK transition or draw timed out")


def native_probe() -> None:
    selection = select_backend()
    configure_backend(selection)
    gi = cast(GI, importlib.import_module("gi"))
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_foreign("cairo")
    gtk = cast(Gtk, importlib.import_module("gi.repository.Gtk"))
    ready, _ = gtk.init_check(None)
    assert ready, "No suitable graphical display"
    now = 0.0
    state = OverlayState(clock=lambda: now)
    feed = DemoFeed(clock=lambda: now)
    now = 4.0
    for message in feed.messages():
        if isinstance(message, StateMessage):
            state.apply(message)
    now = 4.1
    state.tick()
    decoder = GdkPixbufDecoder()
    avatar = avatar_decoder(decoder)(demo_avatar(AVATAR_URL))
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda url: avatar if url == AVATAR_URL else None,
        lambda _: None,
    )
    surface = GtkWindowSurface(selection, 0)
    controller = WindowController(surface)
    widget = cast(Widget, surface.window)
    draws = 0
    destroyed = False

    def on_destroy(*_args: object) -> None:
        nonlocal destroyed
        destroyed = True

    def draw(cr: CairoContext, width: int, height: int) -> None:
        nonlocal draws
        assert width > 0 and height > 0
        state.tick()
        renderer.draw(cr, width, height)
        draws += 1

    try:
        surface.window.connect("destroy", on_destroy)
        surface.connect_draw(draw)
        assert not widget.get_visible()
        assert not widget.get_mapped()
        assert widget.get_app_paintable()
        assert not widget.get_accept_focus()
        assert not widget.get_focus_on_map()
        assert widget.get_visual() is not None
        controller.sync(visible=True)
        wait_for(gtk, lambda: widget.get_mapped() and draws > 0)
        previous = draws
        surface.queue_draw()
        wait_for(gtk, lambda: draws > previous)
        assert controller.maintain_stacking()
        controller.sync(visible=False)
        wait_for(gtk, lambda: not widget.get_mapped())
        assert not widget.get_visible()
        controller.sync(visible=True)
        wait_for(gtk, widget.get_mapped)
        controller.sync(visible=False)
        wait_for(gtk, lambda: not widget.get_mapped())
    finally:
        controller.close()
    assert destroyed
    assert controller.closed
    assert not controller.maintain_stacking()


def native_gpu_probe() -> None:
    selection = select_backend()
    configure_backend(selection)
    gi = cast(GI, importlib.import_module("gi"))
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_foreign("cairo")
    gtk = cast(Gtk, importlib.import_module("gi.repository.Gtk"))
    ready, _ = gtk.init_check(None)
    assert ready, "No suitable graphical display"
    state = OverlayState()
    now = 0.0
    feed = DemoFeed(clock=lambda: now)
    now = 4.0
    for message in feed.messages():
        if isinstance(message, StateMessage):
            state.apply(message)
    assert state.stream is not None
    stream_id = state.stream.id
    surface = GtkWindowSurface(selection, 0)
    controller = WindowController(surface)
    try:
        gpu = GpuVideo(surface)
        try:
            renderer = OverlayRenderer(Configuration(), state, lambda _: None, gpu.get)
            gpu.connect_draw(renderer, renderer.draw)
            controller.sync(visible=True)
            overlay = cast(Container, cast(Container, surface.window).get_child())
            canvas = overlay.get_child()
            thumbnail = next(child for child in overlay.get_children() if child != canvas)
            sink_widget = cast(Container, thumbnail).get_child()

            def thumbnail_matches() -> bool:
                canvas_bounds = canvas.get_allocation()
                expected = renderer.video_geometry(canvas_bounds.width, canvas_bounds.height)
                bounds = thumbnail.get_allocation()
                sink_bounds = sink_widget.get_allocation()
                return (
                    expected is not None
                    and thumbnail.translate_coordinates(canvas, 0, 0) == expected[:2]
                    and (bounds.width, bounds.height) == expected[2:]
                    and (sink_bounds.width, sink_bounds.height) == expected[2:]
                    and bounds.width < canvas_bounds.width
                    and bounds.height < canvas_bounds.height
                )

            for width, height, format in (
                (640, 360, "I420"),
                (641, 359, "I420"),
                (360, 640, "I420"),
                (360, 640, "BGRX"),
                (360, 640, "BGRA"),
                (360, 640, "RGBX"),
                (360, 640, "RGBA"),
                (360, 640, "NV12"),
                (360, 640, "I420A"),
                (360, 640, "I420"),
            ):
                frame = VideoFrameMessage(
                    stream_id,
                    width,
                    height,
                    bytes([128]) * video_frame_size(width, height, format),
                    format,
                )
                assert gpu.apply(frame, {stream_id})

                def rendered() -> bool:
                    gpu.present(renderer, changed=True)
                    gpu.queue_draw()
                    return gpu.rendered_frames > 0

                wait_for(gtk, rendered)
                assert gpu.get(stream_id) is not None
                for position, size in (("top-right", 320), ("bottom-left", 480)):
                    state.preferences = replace(
                        state.preferences, stream_position=position, stream_width=size
                    )
                    gpu.present(renderer, changed=True)
                    wait_for(gtk, thumbnail_matches)
            assert gpu.prune(set())
            assert gpu.get(stream_id) is None
            controller.sync(visible=False)
        finally:
            gpu.close()
    finally:
        controller.close()


@pytest.mark.graphical
def test_native_window_lifecycle() -> None:
    # GTK/GDK may already have selected a backend in another test. A new
    # process guarantees the production selection occurs before native imports.
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve())],
        capture_output=True,
        text=True,
        timeout=25,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.graphical
def test_native_gpu_lifecycle() -> None:
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--gpu"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


if __name__ == "__main__":
    if "--gpu" in sys.argv:
        native_gpu_probe()
    else:
        native_probe()

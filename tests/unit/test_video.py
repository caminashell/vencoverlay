"""GPU playback lifecycle and raw pixel layout without a real display."""

from dataclasses import replace
from typing import cast
from unittest.mock import Mock

import pytest

from vencoverlay.config import Configuration
from vencoverlay.overlay_state import OverlayState
from vencoverlay.protocol import (
    Channel,
    Participant,
    StateMessage,
    StreamState,
    VideoFrameMessage,
    video_frame_size,
)
from vencoverlay.renderer import DrawingAPI, OverlayRenderer
from vencoverlay.video import GpuVideo, VideoSize, video_layout
from vencoverlay.window import GtkWindowSurface


def snapshot() -> StateMessage:
    return StateMessage(
        Channel("voice", "Voice", None, None),
        (Participant("a", "Alice", None, False, False, False, False, False, True),),
        OverlayState().preferences,
        StreamState("stream:a", "a"),
    )


def frame(width: int = 1280, height: int = 720, uid: str = "stream:a") -> VideoFrameMessage:
    return VideoFrameMessage(uid, width, height, bytes(video_frame_size(width, height)))


@pytest.mark.parametrize(("width", "height"), [(1280, 720), (641, 359), (359, 641)])
def test_tight_plane_layout(width: int, height: int) -> None:
    planes, offsets, strides = video_layout(width, height, "I420")
    assert planes == 3
    assert offsets[1] == width * height
    assert strides == [width, (width + 1) // 2, (width + 1) // 2, 0]
    assert offsets[2] + strides[2] * ((height + 1) // 2) == video_frame_size(width, height)


def test_gpu_submits_latest_frame_without_redrawing_voice(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock],
) -> None:
    gpu, gst, gst_video, source, widget, clock = player
    state = OverlayState()
    state.apply(snapshot())
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda _: None,
        gpu.get,
        native=cast(DrawingAPI, Mock()),
    )
    first = frame()
    assert not gpu.apply(frame(uid="stream:other"), {first.id})
    assert gpu.apply(first, {first.id})
    assert not gpu.apply(first, {first.id})
    gpu.present(renderer, changed=True)
    assert gpu.get(first.id) == VideoSize(1280, 720)
    source.emit.assert_called_once()
    gst_video.buffer_add_video_meta_full.assert_called_once()
    assert not gpu.apply(first, {first.id})
    gpu.present(renderer, changed=False)
    assert source.emit.call_count == 2
    assert gst.parse_launch.return_value.set_state.call_count == 1
    state.preferences = replace(state.preferences, stream_opacity=0.4)
    gpu.present(renderer, changed=True)
    widget.set_opacity.assert_called_once_with(0.4)
    assert gpu.apply(frame(641, 359), {first.id})
    gpu.present(renderer, changed=True)
    assert gst.parse_launch.return_value.set_state.call_count == 3
    clock.return_value = 4.0
    assert gpu.prune({first.id})
    assert gpu.get(first.id) is None
    gpu.close()
    gst.parse_launch.return_value.get_bus.return_value.remove_signal_watch.assert_called_once()


def test_gpu_thumbnail_layout(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock], video_container: Mock
) -> None:
    gpu, gst, _, _, _, _ = player
    gst.ElementFactory.make.return_value.set_property.assert_any_call("ignore-alpha", False)
    state = OverlayState()
    state.apply(snapshot())
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, gpu.get, native=cast(DrawingAPI, Mock())
    )
    first = frame()
    gpu.apply(first, {first.id})
    for position, size in (("top-right", 320), ("bottom-left", 480)):
        state.preferences = replace(state.preferences, stream_position=position, stream_width=size)
        gpu.present(renderer, changed=True)
        geometry = renderer.video_geometry(1200, 1000)
        assert geometry is not None
        x, y, w, h = geometry
        video_container.set_margin_start.assert_called_with(x)
        video_container.set_margin_top.assert_called_with(y)
        video_container.set_margin_end.assert_called_with(1200 - x - w)
        video_container.set_margin_bottom.assert_called_with(1000 - y - h)
        assert w < 1200 and h < 1000
        radius = renderer.stream_corner_radius(state.preferences.scale)
        gst.Structure.new_from_string.assert_called_with(
            f"corners, display_width=(float){w}, display_height=(float){h},"
            + f"radius=(float){radius}"
        )
    assert video_container.set_margin_start.call_count == 2
    gpu.present(renderer, changed=False)
    assert video_container.set_margin_start.call_count == 2
    assert gst.Structure.new_from_string.call_count == 2
    state.preferences = replace(state.preferences, style="mac")
    gpu.present(renderer, changed=True)
    assert gst.Structure.new_from_string.call_count == 3
    assert renderer.stream_corner_radius(state.preferences.scale) == 16 * state.preferences.scale
    gpu.clear()
    video_container.hide.assert_called()
    gpu.close()


def test_gpu_label_fades_without_continuous_voice_redraw(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock],
) -> None:
    gpu, _, _, _, _, clock = player
    state = OverlayState()
    state.apply(snapshot())
    renderer = OverlayRenderer(
        Configuration(),
        state,
        lambda _: None,
        gpu.get,
        clock=clock,
        native=cast(DrawingAPI, Mock()),
    )
    first = frame()
    for elapsed in (0.0, 7.5, 15.0):
        clock.return_value = elapsed
        gpu.apply(first, {first.id})
        assert renderer.update_video_label()
        assert not renderer.needs_continuous_redraw
    clock.return_value = 16.0
    gpu.apply(first, {first.id})
    assert not renderer.update_video_label()
    state.stream = None
    gpu.prune(set())
    renderer.update_video_label()
    state.stream = StreamState(first.id, "a")
    assert gpu.apply(first, {first.id})
    assert renderer.update_video_label()
    gpu.close()


@pytest.mark.parametrize(
    "name", ["appsrc", "glupload", "glcolorconvert", "glshader", "glsinkbin", "gtkglsink"]
)
@pytest.mark.parametrize("unloadable", [False, True])
def test_gpu_missing_element_fails_before_pipeline(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock], name: str, unloadable: bool
) -> None:
    gpu, gst, _, _, _, _ = player
    gpu.close()
    gst.parse_launch.reset_mock()
    feature = Mock()
    feature.load.return_value = None
    available = Mock()

    def find_element(element: str) -> Mock | None:
        if element == name:
            return feature if unloadable else None
        return available

    gst.ElementFactory.find.side_effect = find_element
    with pytest.raises(RuntimeError, match=f"Missing GStreamer element: {name}"):
        GpuVideo(cast(GtkWindowSurface, Mock()))
    gst.parse_launch.assert_not_called()


def test_gpu_rejects_unsupported_gstreamer(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock],
) -> None:
    gpu, gst, _, _, _, _ = player
    gpu.close()
    gst.parse_launch.reset_mock()
    gst.version.return_value = (1, 18, 6, 0)
    with pytest.raises(RuntimeError, match=r"GStreamer 1\.20 or newer"):
        GpuVideo(cast(GtkWindowSurface, Mock()))
    gst.parse_launch.assert_not_called()


@pytest.mark.parametrize(
    ("format", "gst_name", "planes", "offsets", "strides"),
    [
        ("BGRX", "BGRx", 1, [0, 0, 0, 0], [12, 0, 0, 0]),
        ("BGRA", "BGRA", 1, [0, 0, 0, 0], [12, 0, 0, 0]),
        ("RGBX", "RGBx", 1, [0, 0, 0, 0], [12, 0, 0, 0]),
        ("RGBA", "RGBA", 1, [0, 0, 0, 0], [12, 0, 0, 0]),
        ("NV12", "NV12", 2, [0, 9, 0, 0], [3, 4, 0, 0]),
        ("I420A", "A420", 4, [0, 9, 13, 17], [3, 2, 2, 3]),
    ],
)
def test_gpu_switches_pixel_format_without_resolution_change(
    player: tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock],
    format: str,
    gst_name: str,
    planes: int,
    offsets: list[int],
    strides: list[int],
) -> None:
    gpu, gst, gst_video, source, _, _ = player
    state = OverlayState()
    state.apply(snapshot())
    renderer = OverlayRenderer(
        Configuration(), state, lambda _: None, gpu.get, native=cast(DrawingAPI, Mock())
    )
    first = frame(3, 3)
    assert gpu.apply(first, {first.id})
    gpu.present(renderer, changed=True)
    second = VideoFrameMessage(first.id, 3, 3, bytes(video_frame_size(3, 3, format)), format)
    assert gpu.apply(second, {first.id})
    gpu.present(renderer, changed=True)
    assert gst.parse_launch.return_value.set_state.call_count == 3
    colorimetry = "bt709" if format in ("I420A", "NV12") else "sRGB"
    gst.Caps.from_string.assert_called_with(
        f"video/x-raw,format={gst_name},width=3,height=3,"
        + f"framerate=0/1,pixel-aspect-ratio=1/1,colorimetry={colorimetry}"
    )
    gst_video.VideoFormat.from_string.assert_called_with(gst_name)
    gst_video.buffer_add_video_meta_full.assert_called_with(
        gst.Buffer.new_allocate.return_value,
        gst_video.VideoFrameFlags.NONE,
        gst_video.VideoFormat.from_string.return_value,
        3,
        3,
        planes,
        offsets,
        strides,
    )
    assert not gpu.apply(second, {first.id})
    gpu.present(renderer, changed=False)
    assert gst.parse_launch.return_value.set_state.call_count == 3
    assert source.emit.call_count == 3
    assert gpu.apply(first, {first.id})
    gpu.present(renderer, changed=True)
    gst_video.VideoFormat.from_string.assert_called_with("I420")
    gpu.close()

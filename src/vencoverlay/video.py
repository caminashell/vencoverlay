"""Owner-thread raw video playback through the GTK3 OpenGL video sink."""

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic
from typing import Protocol, cast

from vencoverlay.protocol import VideoFrameMessage, video_planes
from vencoverlay.renderer import CairoContext, OverlayRenderer
from vencoverlay.window import GtkWindowSurface

logger = logging.getLogger(__name__)
FRAME_TTL = 4.0
CORNER_SHADER = """#version 100
#ifdef GL_ES
precision mediump float;
#endif
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float display_width;
uniform float display_height;
uniform float radius;

void main() {
    vec2 size = vec2(display_width, display_height);
    float r = min(radius, min(size.x, size.y) * 0.5);
    vec2 corner = max(abs(v_texcoord - 0.5) * size - size * 0.5 + r, 0.0);
    float alpha = 1.0 - smoothstep(r - 0.5, r + 0.5, length(corner));
    vec3 rgb = texture2D(tex, v_texcoord).rgb;
    gl_FragColor = vec4(rgb * alpha, alpha);
}
"""


class _GI(Protocol):
    def require_version(self, namespace: str, version: str) -> None: ...


class _Widget(Protocol):
    def connect(self, name: str, callback: Callable[..., object]) -> int: ...
    def show(self) -> None: ...
    def hide(self) -> None: ...
    def set_no_show_all(self, value: bool) -> None: ...
    def set_app_paintable(self, value: bool) -> None: ...
    def set_has_window(self, value: bool) -> None: ...
    def set_opacity(self, value: float) -> None: ...
    def queue_draw(self) -> None: ...
    def set_direction(self, direction: object) -> None: ...
    def set_margin_start(self, margin: int) -> None: ...
    def set_margin_end(self, margin: int) -> None: ...
    def set_margin_top(self, margin: int) -> None: ...
    def set_margin_bottom(self, margin: int) -> None: ...
    def get_allocated_width(self) -> int: ...
    def get_allocated_height(self) -> int: ...


class _Container(_Widget, Protocol):
    def add(self, widget: _Widget) -> None: ...
    def add_overlay(self, widget: _Widget) -> None: ...
    def set_overlay_pass_through(self, widget: _Widget, enabled: bool) -> None: ...


class _TextDirection(Protocol):
    LTR: object


class _Gtk(Protocol):
    TextDirection: _TextDirection

    def Overlay(self) -> _Container: ...
    def DrawingArea(self) -> _Widget: ...


class _Buffer(Protocol):
    def fill(self, offset: int, data: bytes) -> int: ...


class _BufferFactory(Protocol):
    def new_allocate(self, allocator: None, size: int, params: None) -> _Buffer: ...


class _Caps(Protocol):
    def from_string(self, text: str) -> object: ...


class _Structure(Protocol):
    def new_from_string(self, text: str) -> object | None: ...


class _Element(Protocol):
    def set_property(self, name: str, value: object) -> None: ...
    def get_property(self, name: str) -> object: ...
    def emit(self, name: str, *args: object) -> object: ...


class _Bus(Protocol):
    def add_signal_watch(self) -> None: ...
    def remove_signal_watch(self) -> None: ...
    def connect(self, name: str, callback: Callable[..., object]) -> int: ...
    def disconnect(self, handler: int) -> None: ...


class _Pipeline(Protocol):
    def get_by_name(self, name: str) -> _Element | None: ...
    def get_bus(self) -> _Bus: ...
    def set_state(self, state: object) -> object: ...


class _Feature(Protocol):
    def load(self) -> object | None: ...


class _Factory(Protocol):
    def find(self, name: str) -> _Feature | None: ...
    def make(self, name: str) -> _Element | None: ...


class _States(Protocol):
    PLAYING: object
    NULL: object


class _Changes(Protocol):
    FAILURE: object


class _Flow(Protocol):
    OK: object


class _Gst(Protocol):
    Buffer: _BufferFactory
    Caps: _Caps
    Structure: _Structure
    ElementFactory: _Factory
    State: _States
    StateChangeReturn: _Changes
    FlowReturn: _Flow

    def init(self, argv: None) -> None: ...
    def version(self) -> tuple[int, int, int, int]: ...
    def parse_launch(self, description: str) -> _Pipeline: ...


class _VideoFlags(Protocol):
    NONE: object


class _Formats(Protocol):
    def from_string(self, format: str) -> object: ...


class _GstVideo(Protocol):
    VideoFrameFlags: _VideoFlags
    VideoFormat: _Formats

    def buffer_add_video_meta_full(
        self,
        buffer: _Buffer,
        flags: object,
        format: object,
        width: int,
        height: int,
        planes: int,
        offsets: list[int],
        strides: list[int],
    ) -> object: ...


class _Stats(Protocol):
    def get_value(self, name: str) -> object: ...


class _ErrorMessage(Protocol):
    def parse_error(self) -> tuple[object, str | None]: ...


@dataclass(frozen=True, slots=True)
class VideoSize:
    width: int
    height: int

    def get_width(self) -> int:
        return self.width

    def get_height(self) -> int:
        return self.height


def video_layout(width: int, height: int, format: str) -> tuple[int, list[int], list[int]]:
    planes = video_planes(width, height, format)
    offsets, strides = [0] * 4, [0] * 4
    size = 0
    for index, (stride, rows) in enumerate(planes):
        offsets[index], strides[index] = size, stride
        size += stride * rows
    return len(planes), offsets, strides


def gst_format(format: str) -> str:
    return {"BGRX": "BGRx", "RGBX": "RGBx", "I420A": "A420"}.get(format, format)


class GpuVideo:
    """Keep one pending frame, one pipeline and one independently positioned widget."""

    def __init__(
        self, surface: GtkWindowSurface, *, clock: Callable[[], float] = monotonic
    ) -> None:
        gi = cast(_GI, importlib.import_module("gi"))
        gi.require_version("Gst", "1.0")
        gi.require_version("GstVideo", "1.0")
        self._gst = cast(_Gst, importlib.import_module("gi.repository.Gst"))
        self._gst_video = cast(_GstVideo, importlib.import_module("gi.repository.GstVideo"))
        gtk = cast(_Gtk, importlib.import_module("gi.repository.Gtk"))
        self._gst.init(None)
        if self._gst.version()[:2] < (1, 20):
            raise RuntimeError("GStreamer 1.20 or newer is required")
        for name in ("appsrc", "glupload", "glcolorconvert", "glshader", "glsinkbin", "gtkglsink"):
            factory = self._gst.ElementFactory.find(name)
            if factory is None or factory.load() is None:
                raise RuntimeError(f"Missing GStreamer element: {name}; see the installation guide")
        self._pipeline = self._gst.parse_launch(
            "appsrc name=input is-live=true format=time do-timestamp=true "
            + "block=false max-buffers=1 max-bytes=0 max-time=0 leaky-type=downstream "
            + "! glupload ! glcolorconvert ! glshader name=corners ! glsinkbin name=output"
        )
        source = self._pipeline.get_by_name("input")
        corners = self._pipeline.get_by_name("corners")
        output = self._pipeline.get_by_name("output")
        sink = self._gst.ElementFactory.make("gtkglsink")
        if source is None or corners is None or output is None or sink is None:
            raise RuntimeError("GStreamer OpenGL playback elements unavailable")
        self._source = source
        self._corners = corners
        corners.set_property("fragment", CORNER_SHADER)
        self._sink = sink
        sink.set_property("ignore-alpha", False)
        sink.set_property("sync", False)
        sink.set_property("enable-last-sample", False)
        output.set_property("sink", sink)
        self._widget = cast(_Widget, sink.get_property("widget"))
        self._overlay = gtk.Overlay()
        self._canvas = gtk.DrawingArea()
        self._video = gtk.Overlay()
        self._decoration = gtk.DrawingArea()
        self._decoration.set_has_window(False)
        self._decoration.set_app_paintable(True)
        self._overlay.add(self._canvas)
        self._video.add(self._widget)
        self._video.add_overlay(self._decoration)
        self._video.set_overlay_pass_through(self._decoration, True)
        self._overlay.add_overlay(self._video)
        self._overlay.set_overlay_pass_through(self._video, True)
        self._video.set_direction(gtk.TextDirection.LTR)
        self._video.set_no_show_all(True)
        self._widget.show()
        self._decoration.show()
        self._video.hide()
        cast(_Container, surface.window).add(self._overlay)
        self._bus = self._pipeline.get_bus()
        self._bus.add_signal_watch()
        self._handler = self._bus.connect("message::error", self._error)
        self._clock = clock
        self._id: str | None = None
        self._size: VideoSize | None = None
        self._format: str | None = None
        self._born = 0.0
        self._pending: VideoFrameMessage | None = None
        self._margins: tuple[int, int, int, int] | None = None
        self._corner_geometry: tuple[int, int, float] | None = None
        self._playing = False
        self._failed = False
        self._opacity = 1.0

    def connect_draw(
        self, renderer: OverlayRenderer, draw: Callable[[CairoContext, int, int], None]
    ) -> None:
        def paint(widget: _Widget, cr: CairoContext) -> bool:
            draw(cr, widget.get_allocated_width(), widget.get_allocated_height())
            return False

        def decorate(widget: _Widget, cr: CairoContext) -> bool:
            renderer.draw_video_decoration(
                cr, widget.get_allocated_width(), widget.get_allocated_height()
            )
            return False

        self._canvas.connect("draw", paint)
        self._decoration.connect("draw", decorate)

    def _error(self, _bus: _Bus, message: _ErrorMessage) -> None:
        logger.error("GPU video playback failed: %s", message.parse_error())
        self._failed = True

    def apply(self, message: VideoFrameMessage, stream_ids: set[str]) -> bool:
        if self._failed or message.id not in stream_ids:
            return False
        size = VideoSize(message.width, message.height)
        changed = self._id != message.id or self._size != size or self._format != message.format
        if changed:
            self.clear()
        self._id, self._size, self._format = message.id, size, message.format
        self._born = self._clock()
        self._pending = message
        return changed

    def get(self, stream_id: str) -> VideoSize | None:
        if self._id != stream_id or self._clock() - self._born >= FRAME_TTL:
            return None
        return self._size

    def prune(self, stream_ids: set[str]) -> bool:
        if self._id is not None and (
            self._failed or self._id not in stream_ids or self.get(self._id) is None
        ):
            self.clear()
            return True
        return False

    def _stop(self) -> None:
        if self._playing:
            self._pipeline.set_state(self._gst.State.NULL)
            self._playing = False
        if self._margins is not None:
            self._video.hide()
        self._margins = None
        self._corner_geometry = None

    def clear(self) -> None:
        self._stop()
        self._id = None
        self._size = None
        self._format = None
        self._pending = None

    def present(self, renderer: OverlayRenderer, *, changed: bool) -> None:
        label_changed = renderer.update_video_label()
        width = self._canvas.get_allocated_width()
        height = self._canvas.get_allocated_height()
        geometry = renderer.video_geometry(width, height)
        if geometry is None or self._failed:
            self._stop()
            return
        x, y, w, h = geometry
        margins = x, y, max(0, width - x - w), max(0, height - y - h)
        if margins != self._margins:
            self._video.set_margin_start(margins[0])
            self._video.set_margin_top(margins[1])
            self._video.set_margin_end(margins[2])
            self._video.set_margin_bottom(margins[3])
            self._margins = margins
            self._video.show()
        radius = renderer.stream_corner_radius(renderer.state.preferences.scale)
        corner_geometry = w, h, radius
        if corner_geometry != self._corner_geometry:
            uniforms = self._gst.Structure.new_from_string(
                f"corners, display_width=(float){w}, display_height=(float){h},"
                + f"radius=(float){radius}"
            )
            self._corners.set_property("uniforms", uniforms)
            self._corner_geometry = corner_geometry
        opacity = renderer.state.preferences.stream_opacity
        if opacity != self._opacity:
            self._widget.set_opacity(opacity)
            self._opacity = opacity
        if label_changed and not changed:
            self._decoration.queue_draw()
        frame, self._pending = self._pending, None
        if frame is None:
            return
        format = gst_format(frame.format)
        if not self._playing:
            colorimetry = "bt709" if frame.format in ("I420", "I420A", "NV12") else "sRGB"
            caps = self._gst.Caps.from_string(
                f"video/x-raw,format={format},width={frame.width},height={frame.height},"
                + f"framerate=0/1,pixel-aspect-ratio=1/1,colorimetry={colorimetry}"
            )
            self._source.set_property("caps", caps)
            if (
                self._pipeline.set_state(self._gst.State.PLAYING)
                == self._gst.StateChangeReturn.FAILURE
            ):
                self._failed = True
                self._pipeline.set_state(self._gst.State.NULL)
                logger.error("Unable to start GPU video playback")
                return
            self._playing = True
        buffer = self._gst.Buffer.new_allocate(None, len(frame.pixels), None)
        buffer.fill(0, frame.pixels)
        planes, offsets, strides = video_layout(frame.width, frame.height, frame.format)
        self._gst_video.buffer_add_video_meta_full(
            buffer,
            self._gst_video.VideoFrameFlags.NONE,
            self._gst_video.VideoFormat.from_string(format),
            frame.width,
            frame.height,
            planes,
            offsets,
            strides,
        )
        if self._source.emit("push-buffer", buffer) != self._gst.FlowReturn.OK:
            self._failed = True
            logger.error("GPU video buffer submission failed")

    @property
    def rendered_frames(self) -> int:
        stats = cast(_Stats, self._sink.get_property("stats"))
        rendered = stats.get_value("rendered")
        return rendered if isinstance(rendered, int) else 0

    def queue_draw(self) -> None:
        self._canvas.queue_draw()
        self._decoration.queue_draw()

    def close(self) -> None:
        self.clear()
        self._bus.disconnect(self._handler)
        self._bus.remove_signal_watch()

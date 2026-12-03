from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import pytest

from vencoverlay import video
from vencoverlay.video import GpuVideo
from vencoverlay.window import GtkWindowSurface


@pytest.fixture
def video_container() -> Mock:
    return Mock()


@pytest.fixture
def player(
    monkeypatch: pytest.MonkeyPatch, video_container: Mock
) -> tuple[GpuVideo, Mock, Mock, Mock, Mock, Mock]:
    gst, gst_video, gtk = Mock(), Mock(), Mock()
    gst.version.return_value = (1, 26, 11, 0)
    pipeline = gst.parse_launch.return_value
    source, corners, output = Mock(), Mock(), Mock()
    pipeline.get_by_name.side_effect = {
        "input": source,
        "corners": corners,
        "output": output,
    }.__getitem__
    source.emit.return_value = gst.FlowReturn.OK
    widget = gst.ElementFactory.make.return_value.get_property.return_value
    canvas = Mock()
    canvas.get_allocated_width.return_value = 1200
    canvas.get_allocated_height.return_value = 1000
    gtk.DrawingArea.side_effect = [canvas, Mock()]
    gtk.Overlay.side_effect = [Mock(), video_container]
    modules = {
        "gi": Mock(),
        "gi.repository.Gst": gst,
        "gi.repository.GstVideo": gst_video,
        "gi.repository.Gtk": gtk,
    }
    monkeypatch.setattr(video, "importlib", SimpleNamespace(import_module=modules.__getitem__))
    clock = Mock(return_value=0.0)
    result = GpuVideo(cast(GtkWindowSurface, Mock()), clock=clock)
    return result, gst, gst_video, source, widget, clock

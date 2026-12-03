"""Wire protocol regression tests."""

import json

import pytest

from vencoverlay.protocol import (
    MAX_MESSAGE_BYTES,
    MAX_VIDEO_BYTES,
    VIDEO_HEADER,
    ProtocolError,
    SpeakingMessage,
    StateMessage,
    StreamState,
    ToastMessage,
    VideoFrameMessage,
    parse_message,
    parse_video_frame,
    video_frame_size,
)


def test_state() -> None:
    raw = b"""{"t":"state","channel":{"id":"1","name":"Call","guild":null,"icon":null},
    "users":[{"id":"2","name":"User","avatar":null,"me":true,"speaking":false,
    "mute":false,"deaf":false,"serverMuted":false,"live":false}],
    "config":{"style":"mac","showNames":"speaking","position":"middle-right",
    "scale":1.2,"opacity":0.9,"accent":"#23a55a","avatarSize":"small",
    "onlySpeaking":true}}"""
    message = parse_message(raw)
    assert isinstance(message, StateMessage)
    assert message.channel is not None
    assert message.channel.id == "1"
    assert message.preferences.style == "mac"


def test_disconnected() -> None:
    message = parse_message(b'{"t":"state","channel":null,"users":[],"config":{}}')
    assert isinstance(message, StateMessage)
    assert message.channel is None
    assert not message.users
    assert message.preferences.scale == 1
    assert message.preferences.stream_list_position == "below"


def test_speaking() -> None:
    assert parse_message(b'{"t":"speaking","id":"2","on":true}') == SpeakingMessage("2", True)


def test_toast() -> None:
    assert parse_message(b'{"t":"toast","kind":"leave","text":"User left","avatar":null}') == (
        ToastMessage("leave", "User left", None)
    )


def test_stream_selection() -> None:
    raw = (
        b'{"t":"state","channel":null,"users":[],"config":{},'
        + b'"stream":{"id":"stream:a:43","owner":"a"}}'
    )
    message = parse_message(raw)
    assert isinstance(message, StateMessage)
    assert message.stream == StreamState("stream:a:43", "a")


@pytest.mark.parametrize(
    "raw",
    [
        b"not JSON",
        b"\xff",
        b"[]",
        b'{"t":"unknown"}',
        b'{"t":"state","channel":null,"users":[],"config":{},"stream":null}',
        b'{"t":"state","channel":null,"users":[],"config":{},"stream":{"id":"a","owner":"a"}}',
        b'{"t":"state","channel":null,"users":[],"config":{},"stream":{"id":"stream:a","owner":2}}',
        b'{"t":"speaking","id":"2","on":1}',
        b'{"t":"speaking","id":2,"on":true}',
        b'{"t":"toast","kind":"other","text":"x"}',
        b'{"t":"frame","id":"2","w":640,"h":480,"data":"YWJj"}',
        b'{"t":"state","users":{}}',
    ],
)
def test_invalid_message(raw: bytes) -> None:
    with pytest.raises(ProtocolError):
        parse_message(raw)


@pytest.mark.parametrize(
    "config",
    [
        {"scale": True},
        {"scale": "1"},
        {"scale": 2},
        {"opacity": float("nan")},
        {"accent": "invalid"},
        {"position": "centre"},
        {"streamPosition": "centre"},
        {"streamWidth": 239},
        {"streamWidth": 641},
        {"streamWidth": 320.5},
        {"streamWidth": True},
        {"streamListPosition": "sideways"},
        {"streamListPosition": True},
        {"streamOpacity": 0.2},
        {"streamOpacity": 1.1},
        {"streamOpacity": True},
        {"streamOpacity": float("nan")},
    ],
)
def test_invalid_preferences(config: dict[str, object]) -> None:
    raw = json.dumps({"t": "state", "channel": None, "users": [], "config": config})
    with pytest.raises(ProtocolError):
        parse_message(raw.encode())


def test_message_limit() -> None:
    with pytest.raises(ProtocolError, match="Message too large"):
        parse_message(b" " * (MAX_MESSAGE_BYTES + 1))


@pytest.mark.parametrize("width,height", [(3840, 2160), (2160, 3840)])
def test_maximum_video_frame(width: int, height: int) -> None:
    key = b"stream:" + b"a" * 249
    assert video_frame_size(width, height) == MAX_VIDEO_BYTES
    pixels = bytes(MAX_VIDEO_BYTES)
    record = VIDEO_HEADER.pack(0, len(key), width, height) + key + pixels
    assert parse_video_frame(record) == VideoFrameMessage(key.decode(), width, height, pixels)
    with pytest.raises(ProtocolError):
        parse_video_frame(record[:-1])
    with pytest.raises(ProtocolError):
        parse_video_frame(record + b"\x00")


@pytest.mark.parametrize(
    ("marker", "format", "size"),
    [
        (0, "I420", 17),
        (1, "BGRX", 36),
        (2, "BGRA", 36),
        (3, "RGBX", 36),
        (4, "RGBA", 36),
        (5, "NV12", 17),
        (6, "I420A", 26),
    ],
)
def test_video_pixel_formats(marker: int, format: str, size: int) -> None:
    key = b"stream:a"
    pixels = bytes(range(size))
    record = VIDEO_HEADER.pack(marker, len(key), 3, 3) + key + pixels
    assert video_frame_size(3, 3, format) == size
    assert parse_video_frame(record) == VideoFrameMessage(key.decode(), 3, 3, pixels, format)
    with pytest.raises(ProtocolError):
        parse_video_frame(record[:-1])
    with pytest.raises(ProtocolError):
        parse_video_frame(record + b"\x00")


def test_packed_video_resolution_limit() -> None:
    assert video_frame_size(1920, 1016, "BGRX") == 7_802_880
    assert video_frame_size(2560, 1392, "BGRX") == 14_254_080
    assert video_frame_size(3840, 2160, "BGRX") == 33_177_600
    with pytest.raises(ProtocolError, match="Video frame too large"):
        video_frame_size(3840, 2161, "BGRX")
    with pytest.raises(ProtocolError, match="Invalid video format"):
        video_frame_size(2, 2, "invalid")
    with pytest.raises(ProtocolError, match="Invalid video header"):
        parse_video_frame(VIDEO_HEADER.pack(7, 8, 2, 2) + b"stream:a" + bytes(16))

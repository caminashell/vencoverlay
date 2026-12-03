"""Typed messages for the existing Vencord bridge wire protocol."""

import json
import math
import re
from dataclasses import dataclass
from struct import Struct
from typing import cast

MAX_MESSAGE_BYTES = 8 * 1024 * 1024
MAX_VIDEO_DIMENSION = 3840
MAX_VIDEO_BYTES = 3840 * 2160 * 3 // 2  # I420-equivalent resolution limit
MAX_VIDEO_ID_BYTES = 256
VIDEO_HEADER = Struct("!BHHH")
VIDEO_FORMATS = ("I420", "BGRX", "BGRA", "RGBX", "RGBA", "NV12", "I420A")


class ProtocolError(ValueError):
    """A message cannot be accepted by the overlay."""


@dataclass(frozen=True, slots=True)
class Channel:
    id: str
    name: str
    guild: str | None
    icon: str | None


@dataclass(frozen=True, slots=True)
class Participant:
    id: str
    name: str
    avatar: str | None
    me: bool
    speaking: bool
    mute: bool
    deaf: bool
    server_muted: bool
    live: bool


@dataclass(frozen=True, slots=True)
class Preferences:
    position: str
    scale: float
    opacity: float
    accent: str
    style: str
    show_names: str
    avatar_size: str
    only_speaking: bool
    stream_position: str = "top-right"
    stream_width: int = 320
    stream_opacity: float = 1.0
    stream_list_position: str = "below"


@dataclass(frozen=True, slots=True)
class StreamState:
    id: str
    owner: str


@dataclass(frozen=True, slots=True)
class StateMessage:
    channel: Channel | None
    users: tuple[Participant, ...]
    preferences: Preferences
    stream: StreamState | None = None


@dataclass(frozen=True, slots=True)
class SpeakingMessage:
    id: str
    on: bool


@dataclass(frozen=True, slots=True)
class ToastMessage:
    kind: str
    text: str
    avatar: str | None


@dataclass(frozen=True, slots=True)
class VideoFrameMessage:
    id: str
    width: int
    height: int
    pixels: bytes
    format: str = "I420"


def video_planes(width: int, height: int, format: str) -> list[tuple[int, int]]:
    _integer(width, 1, MAX_VIDEO_DIMENSION)
    _integer(height, 1, MAX_VIDEO_DIMENSION)
    cw, ch = (width + 1) // 2, (height + 1) // 2
    if width * height + 2 * cw * ch > MAX_VIDEO_BYTES:
        raise ProtocolError("Video frame too large")
    if format == "I420":
        return [(width, height), (cw, ch), (cw, ch)]
    if format == "I420A":
        return [(width, height), (cw, ch), (cw, ch), (width, height)]
    if format == "NV12":
        return [(width, height), (2 * cw, ch)]
    if format in ("BGRX", "BGRA", "RGBX", "RGBA"):
        return [(4 * width, height)]
    raise ProtocolError("Invalid video format")


def video_frame_size(width: int, height: int, format: str = "I420") -> int:
    return sum(stride * rows for stride, rows in video_planes(width, height, format))


def video_record_size(raw: bytes | bytearray) -> int:
    if len(raw) < VIDEO_HEADER.size:
        raise ProtocolError("Incomplete video header")
    marker, id_size, width, height = cast(tuple[int, int, int, int], VIDEO_HEADER.unpack_from(raw))
    if marker >= len(VIDEO_FORMATS) or not 1 <= id_size <= MAX_VIDEO_ID_BYTES:
        raise ProtocolError("Invalid video header")
    return VIDEO_HEADER.size + id_size + video_frame_size(width, height, VIDEO_FORMATS[marker])


def parse_video_frame(raw: bytes) -> VideoFrameMessage:
    if len(raw) != video_record_size(raw):
        raise ProtocolError("Invalid video record size")
    marker, id_size, width, height = cast(tuple[int, int, int, int], VIDEO_HEADER.unpack_from(raw))
    end = VIDEO_HEADER.size + id_size
    try:
        stream_id = raw[VIDEO_HEADER.size : end].decode("utf-8")
    except UnicodeError as exc:
        raise ProtocolError("Invalid video stream ID") from exc
    if not stream_id.startswith("stream:") or len(stream_id) <= 7:
        raise ProtocolError("Invalid video stream ID")
    return VideoFrameMessage(stream_id, width, height, raw[end:], VIDEO_FORMATS[marker])


Message = StateMessage | SpeakingMessage | ToastMessage


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ProtocolError("Expected a JSON object")
    return cast(dict[str, object], value)


def _string(value: object) -> str:
    if not isinstance(value, str):
        raise ProtocolError("Expected a string")
    return value


def _nullable(value: object) -> str | None:
    return None if value is None else _string(value)


def _bool(value: object) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError("Expected a boolean")
    return value


def _integer(value: object, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ProtocolError("Integer outside allowed range")
    return value


def _number(value: object, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError("Expected a number")
    if not low <= value <= high or not math.isfinite(value):
        raise ProtocolError("Number outside allowed range")
    return float(value)


def _choice(value: object, choices: tuple[str, ...]) -> str:
    result = _string(value)
    if result not in choices:
        raise ProtocolError("Unsupported option")
    return result


def _channel(value: object) -> Channel | None:
    if value is None:
        return None
    data = _object(value)
    return Channel(
        _string(data.get("id")),
        _string(data.get("name")),
        _nullable(data.get("guild")),
        _nullable(data.get("icon")),
    )


def _participant(value: object) -> Participant:
    data = _object(value)
    return Participant(
        _string(data.get("id")),
        _string(data.get("name")),
        _nullable(data.get("avatar")),
        _bool(data.get("me")),
        _bool(data.get("speaking")),
        _bool(data.get("mute")),
        _bool(data.get("deaf")),
        _bool(data.get("serverMuted")),
        _bool(data.get("live")),
    )


def _preferences(value: object) -> Preferences:
    data = _object(value)
    accent = _string(data.get("accent", "#23a55a"))
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", accent):
        raise ProtocolError("Invalid accent colour")
    return Preferences(
        _choice(
            data.get("position", "top-left"),
            (
                "top-left",
                "top-right",
                "bottom-left",
                "bottom-right",
                "middle-left",
                "middle-right",
            ),
        ),
        _number(data.get("scale", 1), 0.6, 1.8),
        _number(data.get("opacity", 0.85), 0.3, 1),
        accent,
        _choice(data.get("style", "discord"), ("discord", "mac")),
        _choice(data.get("showNames", "always"), ("always", "speaking", "never")),
        _choice(data.get("avatarSize", "large"), ("large", "small")),
        _bool(data.get("onlySpeaking", False)),
        _choice(
            data.get("streamPosition", "top-right"),
            ("top-left", "top-right", "bottom-left", "bottom-right", "middle-left", "middle-right"),
        ),
        _integer(data.get("streamWidth", 320), 240, 640),
        _number(data.get("streamOpacity", 1), 0.3, 1),
        _choice(data.get("streamListPosition", "below"), ("above", "below")),
    )


def _stream(value: object) -> StreamState:
    data = _object(value)
    if set(data) != {"id", "owner"}:
        raise ProtocolError("Invalid stream selection")
    key = _string(data["id"])
    owner = _string(data["owner"])
    if not key.startswith("stream:") or len(key) <= 7 or not owner:
        raise ProtocolError("Invalid stream selection")
    return StreamState(key, owner)


def parse_message(raw: bytes) -> Message:
    """Parse one UTF-8 JSON message; image decoding belongs to the image service."""
    if len(raw) > MAX_MESSAGE_BYTES:
        raise ProtocolError("Message too large")
    try:
        value: object = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ProtocolError("Invalid JSON message") from exc
    data = _object(value)
    kind = data.get("t")
    if kind == "state":
        users = data.get("users")
        if not isinstance(users, list):
            raise ProtocolError("Expected a participant array")
        participants = tuple(_participant(user) for user in cast(list[object], users))
        if len({user.id for user in participants}) != len(participants):
            raise ProtocolError("Duplicate participant ID")
        return StateMessage(
            _channel(data.get("channel")),
            participants,
            _preferences(data.get("config", {})),
            _stream(data["stream"]) if "stream" in data else None,
        )
    if kind == "speaking":
        return SpeakingMessage(_string(data.get("id")), _bool(data.get("on")))
    if kind == "toast":
        return ToastMessage(
            _choice(data.get("kind"), ("join", "leave")),
            _string(data.get("text")),
            _nullable(data.get("avatar")),
        )
    raise ProtocolError("Unsupported message type")

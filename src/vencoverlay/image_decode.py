"""Bounded native PNG avatar decoding."""

import importlib
import struct
from collections.abc import Callable
from typing import Protocol, cast

MAX_AVATAR_BYTES = 512 * 1024


class ImageLoader[T](Protocol):
    def decode(self, data: bytes, *, max_dimension: int) -> T: ...


def image_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) >= 33 and data[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        return struct.unpack(">II", data[16:24])
    raise ValueError("Invalid PNG header")


def checked_dimensions(data: bytes) -> tuple[int, int]:
    if not data or len(data) > MAX_AVATAR_BYTES:
        raise ValueError("Invalid image size")
    width, height = image_dimensions(data)
    if not (1 <= width <= 256 and 1 <= height <= 256):
        raise ValueError("Image dimensions exceed limits")
    return width, height


class Pixbuf(Protocol):
    def get_width(self) -> int: ...
    def get_height(self) -> int: ...


class _Loader(Protocol):
    def set_size(self, width: int, height: int) -> None: ...
    def write(self, data: bytes) -> bool: ...
    def close(self) -> bool: ...
    def get_pixbuf(self) -> Pixbuf | None: ...


class _LoaderFactory(Protocol):
    def new_with_type(self, image_type: str) -> _Loader: ...


class _PixbufModule(Protocol):
    PixbufLoader: _LoaderFactory


class _GI(Protocol):
    def require_version(self, namespace: str, version: str) -> None: ...


class _GLib(Protocol):
    Error: type[Exception]


class GdkPixbufDecoder:
    """Load GI lazily; native errors become recoverable ValueErrors."""

    def __init__(self) -> None:
        gi = cast(_GI, importlib.import_module("gi"))
        gi.require_version("GdkPixbuf", "2.0")
        self._native = cast(_PixbufModule, importlib.import_module("gi.repository.GdkPixbuf"))
        self._error = cast(_GLib, importlib.import_module("gi.repository.GLib")).Error

    def decode(self, data: bytes, *, max_dimension: int) -> Pixbuf:
        width, height = checked_dimensions(data)
        if max_dimension < 1:
            raise ValueError("Invalid output limit")
        ratio = min(1.0, max_dimension / max(width, height))
        target = (max(1, round(width * ratio)), max(1, round(height * ratio)))
        try:
            loader = self._native.PixbufLoader.new_with_type("png")
            loader.set_size(*target)
            try:
                if not loader.write(data):
                    raise ValueError("Image write failed")
            finally:
                closed = loader.close()
            if not closed:
                raise ValueError("Image close failed")
            result = loader.get_pixbuf()
        except self._error as exc:
            raise ValueError("Native image decoding failed") from exc
        if result is None or (result.get_width(), result.get_height()) != target:
            raise ValueError("Unexpected decoded image dimensions")
        return result


def avatar_decoder[T](loader: ImageLoader[T]) -> Callable[[bytes], T]:
    def decode(data: bytes) -> T:
        checked_dimensions(data)
        return loader.decode(data, max_dimension=128)

    return decode

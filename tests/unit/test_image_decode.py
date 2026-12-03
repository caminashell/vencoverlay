import base64
import struct

import pytest

from vencoverlay.image_decode import GdkPixbufDecoder, checked_dimensions

# Valid 1x1 PNG fixture.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC"
)
WIDE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAQAAAACACAIAAABr1yBdAAAAdklEQVR4nO3BMQEAAADCoPVPbQ0P"
    "oAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAeDCAjwABfclWBwAAAABJRU5E"
    "rkJggg=="
)


def test_png_dimensions() -> None:
    assert checked_dimensions(PNG) == (1, 1)
    with pytest.raises(ValueError):
        checked_dimensions(PNG[:16] + struct.pack(">II", 257, 1) + PNG[24:])


def test_invalid_header() -> None:
    with pytest.raises(ValueError):
        checked_dimensions(b"bad")


def test_native_png() -> None:
    pytest.importorskip("gi")
    decoder = GdkPixbufDecoder()
    image = decoder.decode(PNG, max_dimension=128)
    assert (image.get_width(), image.get_height()) == (1, 1)
    with pytest.raises(ValueError):
        decoder.decode(PNG[:33], max_dimension=128)


def test_native_scaling() -> None:
    pytest.importorskip("gi")
    decoder = GdkPixbufDecoder()
    image = decoder.decode(WIDE_PNG, max_dimension=128)
    assert (image.get_width(), image.get_height()) == (128, 64)

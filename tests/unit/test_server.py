"""Exercise the loopback transport without the installed overlay."""

import json
import socket
import ssl
from collections.abc import Generator
from importlib.metadata import version
from pathlib import Path
from queue import Empty, Queue

import pytest

from scripts.credentials import provision
from vencoverlay.protocol import (
    VIDEO_HEADER,
    Message,
    SpeakingMessage,
    VideoFrameMessage,
)
from vencoverlay.server import CommunicationServer

WIRE = b'{"t":"speaking","id":"1","on":true}\n'


def read_greeting(client: ssl.SSLSocket) -> None:
    with client.makefile("rb") as stream:
        assert json.loads(stream.readline(257)) == {
            "t": "version",
            "version": version("vencoverlay"),
        }


@pytest.fixture
def bridge(tls_root: Path) -> Generator[tuple[CommunicationServer, Queue[Message | None]]]:
    events: Queue[Message | None] = Queue()
    server = CommunicationServer(0, events.put, lambda: events.put(None), tls_root / "server")
    try:
        yield server, events
    finally:
        server.close()


def test_fragmented_and_combined_messages(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        read_greeting(client)
        client.sendall(WIRE[:8])
        client.sendall(WIRE[8:] + WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)
        assert events.get(timeout=2) == SpeakingMessage("1", True)
    assert events.get(timeout=2) is None


def test_invalid_message_and_reconnect(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(b"invalid\n" + WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)
    assert events.get(timeout=2) is None
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)


def test_oversized_message(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("vencoverlay.server.MAX_MESSAGE_BYTES", 64)
    server, events = bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        read_greeting(client)
        client.sendall(b"x" * 65)
        assert events.get(timeout=2) is None
        assert client.recv(1) == b""


def test_close_active_connection(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        read_greeting(client)
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)
        server.close()
        assert events.get(timeout=2) is None
        assert client.recv(1) == b""


def test_bind_failure(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_root: Path,
) -> None:
    server, events = bridge
    with pytest.raises(OSError):
        CommunicationServer(server.port, events.put, lambda: events.put(None), tls_root / "server")


def test_reject_unauthenticated_connections(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_root: Path,
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with socket.create_connection(("127.0.0.1", server.port), timeout=2) as raw:
        raw.sendall(WIRE)
        try:
            assert raw.recv(1) == b""
        except ConnectionResetError:
            pass
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(tls_root / "client/ca.pem"))
    with (
        pytest.raises(OSError),
        context.wrap_socket(
            socket.create_connection(("127.0.0.1", server.port), timeout=2),
            server_hostname="127.0.0.1",
        ) as client,
    ):
        client.sendall(WIRE)
        client.recv(1)
    with pytest.raises(Empty):
        events.get(timeout=0.1)
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)


def test_idle_handshake_does_not_block_reconnect(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with socket.create_connection(("127.0.0.1", server.port), timeout=3) as raw:
        assert raw.recv(1) == b""
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)


def test_missing_credentials_fail_closed(tmp_path: Path) -> None:
    events: Queue[Message | None] = Queue()
    with pytest.raises(OSError):
        CommunicationServer(0, events.put, lambda: events.put(None), tmp_path)


@pytest.mark.parametrize("mode", ["foreign", "wrong-role", "old-tls", "wrong-host"])
def test_reject_invalid_tls_identity_or_version(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_root: Path,
    tmp_path: Path,
    mode: str,
) -> None:
    server, events = bridge
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(tls_root / "client/ca.pem"))
    directory = tls_root / "client"
    if mode == "foreign":
        other = tmp_path / "other"
        provision(other)
        directory = other / "client"
    elif mode == "wrong-role":
        directory = tls_root / "server"
    elif mode == "old-tls":
        context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
    hostname = "localhost" if mode == "wrong-host" else "127.0.0.1"
    with (
        pytest.raises(ssl.SSLError),
        context.wrap_socket(
            socket.create_connection(("127.0.0.1", server.port), timeout=2),
            server_hostname=hostname,
        ) as client,
    ):
        client.sendall(WIRE)
        client.recv(1)
    with pytest.raises(Empty):
        events.get(timeout=0.1)


@pytest.fixture
def video_bridge(
    tls_root: Path,
) -> Generator[tuple[CommunicationServer, Queue[Message | VideoFrameMessage | None]]]:
    events: Queue[Message | VideoFrameMessage | None] = Queue()
    server = CommunicationServer(
        0, events.put, lambda: events.put(None), tls_root / "server", events.put
    )
    try:
        yield server, events
    finally:
        server.close()


def video_record(key: bytes, width: int, height: int, pixels: bytes) -> bytes:
    return VIDEO_HEADER.pack(0, len(key), width, height) + key + pixels


def test_binary_frames_and_controls_share_authenticated_connection(
    video_bridge: tuple[CommunicationServer, Queue[Message | VideoFrameMessage | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = video_bridge
    key = "stream:example:é".encode()
    pixels = bytes((0, 10, 255)) * 460800
    wire = video_record(key, 1280, 720, pixels)
    odd_pixels = bytes(range(17))
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        with client.makefile("rb") as stream:
            assert json.loads(stream.readline(257)) == {
                "t": "version",
                "version": version("vencoverlay"),
                "video": "i420",
                "rawVideo": True,
            }
        client.sendall(WIRE + wire[:2])
        assert events.get(timeout=2) == SpeakingMessage("1", True)
        client.sendall(wire[2:19])
        with pytest.raises(Empty):
            events.get(timeout=0.05)
        client.sendall(wire[19:] + video_record(key, 3, 3, odd_pixels) + WIRE)
        assert events.get(timeout=2) == VideoFrameMessage(key.decode(), 1280, 720, pixels)
        assert events.get(timeout=2) == VideoFrameMessage(key.decode(), 3, 3, odd_pixels)
        assert events.get(timeout=2) == SpeakingMessage("1", True)
    assert events.get(timeout=2) is None


@pytest.mark.parametrize(
    "invalid",
    [
        VIDEO_HEADER.pack(0, 257, 2, 2),
        VIDEO_HEADER.pack(7, 8, 2, 2),
        VIDEO_HEADER.pack(1, 8, 3840, 2161),
        VIDEO_HEADER.pack(0, 8, 0, 2),
        VIDEO_HEADER.pack(0, 8, 3841, 2),
        VIDEO_HEADER.pack(0, 8, 3840, 3840),
        video_record(b"stream:\xff", 2, 2, b"\x00" * 6),
        video_record(b"not-stream", 2, 2, b"\x00" * 6),
    ],
)
def test_invalid_binary_record_closes_connection(
    video_bridge: tuple[CommunicationServer, Queue[Message | VideoFrameMessage | None]],
    tls_client: ssl.SSLContext,
    invalid: bytes,
) -> None:
    server, events = video_bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(invalid)
        assert events.get(timeout=2) is None
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)


def test_incomplete_video_is_discarded_on_disconnect(
    video_bridge: tuple[CommunicationServer, Queue[Message | VideoFrameMessage | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = video_bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(video_record(b"stream:test", 2, 2, b"\x00" * 5))
    assert events.get(timeout=2) is None
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        client.sendall(WIRE)
        assert events.get(timeout=2) == SpeakingMessage("1", True)


def test_binary_video_requires_consumer(
    bridge: tuple[CommunicationServer, Queue[Message | None]],
    tls_client: ssl.SSLContext,
) -> None:
    server, events = bridge
    with tls_client.wrap_socket(
        socket.create_connection(("127.0.0.1", server.port), timeout=2),
        server_hostname="127.0.0.1",
    ) as client:
        read_greeting(client)
        client.sendall(video_record(b"stream:test", 2, 2, b"\x00" * 6))
        assert events.get(timeout=2) is None

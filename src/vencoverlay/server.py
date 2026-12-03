"""Loopback transport for the Vencord bridge."""

import json
import logging
import socket
import ssl
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from threading import Event, Thread

from vencoverlay.protocol import (
    MAX_MESSAGE_BYTES,
    VIDEO_HEADER,
    Message,
    ProtocolError,
    VideoFrameMessage,
    parse_message,
    parse_video_frame,
    video_record_size,
)

logger = logging.getLogger(__name__)


class CommunicationServer:
    """Own one client at a time; callbacks execute on the server worker.

    Callbacks must return promptly and must not call close(). The runtime is
    responsible for dispatching messages to its graphical thread.
    """

    def __init__(
        self,
        port: int,
        on_message: Callable[[Message], None],
        on_disconnect: Callable[[], None],
        credentials: Path,
        on_video_frame: Callable[[VideoFrameMessage], None] | None = None,
    ) -> None:
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_3
        self._context.verify_mode = ssl.CERT_REQUIRED
        self._context.load_verify_locations(cafile=str(credentials / "ca.pem"))
        self._context.load_cert_chain(credentials / "cert.pem", credentials / "key.pem")
        greeting: dict[str, str | bool] = {"t": "version", "version": version("vencoverlay")}
        if on_video_frame is not None:
            greeting["video"] = "i420"
            greeting["rawVideo"] = True
        self._greeting = (json.dumps(greeting) + "\n").encode()
        self._on_video_frame = on_video_frame
        self._on_message = on_message
        self._on_disconnect = on_disconnect
        self._stop = Event()
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        started = False
        try:
            self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._listener.bind(("127.0.0.1", port))
            self._listener.listen(1)
            self._listener.settimeout(0.2)
            self.port: int = self._listener.getsockname()[1]
            self._worker = Thread(target=self._serve, name="vencoverlay-server")
            self._worker.start()
            started = True
        finally:
            if not started:
                self._listener.close()

    def close(self) -> None:
        """Stop receiving, wait for callbacks to finish and release the port."""
        self._stop.set()
        self._worker.join()
        self._listener.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                logger.exception("Listener failed")
                return
            with client:
                if self._stop.is_set():
                    return
                try:
                    client.settimeout(1.0)
                    secure = self._context.wrap_socket(client, server_side=True)
                except OSError:
                    logger.debug("Bridge TLS handshake rejected")
                    continue
                with secure:
                    if self._stop.is_set():
                        return
                    logger.debug("Authenticated bridge connected")
                    try:
                        secure.settimeout(0.2)
                        secure.sendall(self._greeting)
                        self._receive(secure)
                    except OSError:
                        logger.debug("Bridge connection ended")
                    finally:
                        self._on_disconnect()
                        logger.debug("Bridge disconnected")

    def _receive(self, client: ssl.SSLSocket) -> None:
        pending = bytearray()
        while not self._stop.is_set():
            try:
                chunk = client.recv(65536)
            except TimeoutError:
                continue
            if not chunk:
                return
            pending.extend(chunk)
            while pending and not self._stop.is_set():
                if pending[0] < 32 and pending[0] not in (9, 10, 13):
                    if self._on_video_frame is None:
                        return
                    if len(pending) < VIDEO_HEADER.size:
                        break
                    try:
                        size = video_record_size(pending)
                        if len(pending) < size:
                            break
                        raw_frame = bytes(memoryview(pending)[:size])
                        frame = parse_video_frame(raw_frame)
                    except ProtocolError:
                        logger.warning("Closing bridge connection: invalid video record")
                        return
                    del pending[:size]
                    self._on_video_frame(frame)
                    continue
                end = pending.find(b"\n")
                if end < 0:
                    if len(pending) > MAX_MESSAGE_BYTES:
                        logger.warning("Closing bridge connection: message too large")
                        return
                    break
                if end > MAX_MESSAGE_BYTES:
                    logger.warning("Closing bridge connection: message too large")
                    return
                raw = bytes(pending[:end])
                del pending[: end + 1]
                try:
                    message = parse_message(raw)
                except ProtocolError:
                    logger.debug("Ignoring invalid bridge message")
                    continue
                self._on_message(message)

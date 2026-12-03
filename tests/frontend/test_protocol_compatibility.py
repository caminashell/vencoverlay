"""Cross-language tests against the real TypeScript implementation (opt-in)."""

import json
import os
import subprocess
from pathlib import Path
from queue import Queue

import pytest

from vencoverlay.protocol import (
    MAX_MESSAGE_BYTES,
    MAX_VIDEO_BYTES,
    MAX_VIDEO_DIMENSION,
    MAX_VIDEO_ID_BYTES,
    Message,
    SpeakingMessage,
    StateMessage,
    StreamState,
    ToastMessage,
    VideoFrameMessage,
    parse_message,
)
from vencoverlay.server import CommunicationServer

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugin/vencoverlay"
NODE_MODULES = ROOT / "build/vencord-dev/source/node_modules"
RUNNER = Path(__file__).with_name("protocol_runner.cjs")


@pytest.fixture(scope="module")
def compiled_protocol(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Path:
    if not request.config.getoption("--frontend"):
        pytest.skip("requires explicit --frontend opt-in")
    compiler = NODE_MODULES / ".bin/tsc"
    assert compiler.is_file(), "Run ./setup.sh --frontend first"
    output = tmp_path_factory.mktemp("frontend-protocol")
    subprocess.run(
        [
            str(compiler),
            "--strict",
            "--target",
            "ES2022",
            "--module",
            "commonjs",
            "--lib",
            "ES2022,DOM",
            "--skipLibCheck",
            "--outDir",
            str(output),
            str(PLUGIN / "protocol.ts"),
            str(PLUGIN / "voice.ts"),
            str(PLUGIN / "stream.ts"),
        ],
        cwd=ROOT,
        check=True,
        timeout=60,
    )
    return output / "protocol.js"


def run_protocol(compiled: Path, mode: str, tls_root: Path | None = None) -> list[bytes]:
    result = subprocess.run(
        [
            "node",
            str(RUNNER),
            str(compiled),
            mode,
            str(NODE_MODULES / "typescript/lib/typescript.js"),
            str(PLUGIN / "native.ts"),
            str(PLUGIN / "index.ts"),
        ],
        cwd=ROOT,
        env={**os.environ, "VENCOVERLAY_TLS_CLIENT": str(tls_root / "client")}
        if tls_root is not None
        else None,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout.splitlines()


def test_typescript_messages_parse_in_python(compiled_protocol: Path) -> None:
    active, idle, speaking, join, leave = (
        parse_message(raw) for raw in run_protocol(compiled_protocol, "wire")
    )
    assert isinstance(active, StateMessage)
    assert active.channel is not None
    assert active.channel.id == "1"
    assert active.users[0].name == "Zoë 🎮"
    assert active.users[0].deaf and active.users[0].live
    assert active.preferences.position == "middle-right"
    assert active.preferences.style == "mac"
    assert active.preferences.scale == 1.8
    assert active.preferences.opacity == 0.3
    assert active.preferences.accent == "ABCDEF"
    assert active.preferences.stream_position == "bottom-left"
    assert active.preferences.stream_width == 640
    assert active.preferences.stream_opacity == 0.5
    assert active.preferences.stream_list_position == "above"
    assert isinstance(idle, StateMessage)
    assert idle.channel is None and not idle.users
    assert idle.preferences.scale == 1
    assert idle.preferences.stream_position == "top-right"
    assert idle.preferences.stream_width == 320
    assert idle.preferences.stream_opacity == 1.0
    assert idle.preferences.stream_list_position == "below"
    assert speaking == SpeakingMessage("2", False)
    assert join == ToastMessage("join", "Zoë 🎮 joined\nvoice", None)
    assert leave == ToastMessage("leave", "Zoë 🎮 joined\nvoice", None)


def test_typescript_normalisation_and_limits(compiled_protocol: Path) -> None:
    (raw,) = run_protocol(compiled_protocol, "boundaries")
    limits: object = json.loads(raw)
    assert limits == [MAX_MESSAGE_BYTES, MAX_VIDEO_BYTES, MAX_VIDEO_DIMENSION, MAX_VIDEO_ID_BYTES]


def test_native_ipc_rejects_invalid_payloads(compiled_protocol: Path, tls_root: Path) -> None:
    state, stream_state = (
        parse_message(raw) for raw in run_protocol(compiled_protocol, "native", tls_root)
    )
    assert isinstance(state, StateMessage)
    assert state.users[0].id == "2"
    assert isinstance(stream_state, StateMessage)
    assert stream_state.stream == StreamState("stream:example:43", "3")


def test_native_connection_lifecycle(compiled_protocol: Path, tls_root: Path) -> None:
    run_protocol(compiled_protocol, "lifecycle", tls_root)


def test_native_reconnects_after_overlay_restart(compiled_protocol: Path, tls_root: Path) -> None:
    run_protocol(compiled_protocol, "reconnect", tls_root)


def test_renderer_synchronises_new_connections(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "renderer")


def test_voice_membership_and_speaking_lifecycle(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "voice")


def test_renderer_voice_channel_transitions(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "voice-renderer")


def test_renderer_settings_defaults_and_live_changes(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "settings-renderer")


def test_screen_share_capture_and_selection(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "stream")


def test_renderer_screen_share_lifecycle(compiled_protocol: Path) -> None:
    run_protocol(compiled_protocol, "stream-renderer")


def test_native_binary_video_transport(compiled_protocol: Path, tls_root: Path) -> None:
    events: Queue[Message | VideoFrameMessage | None] = Queue()
    server = CommunicationServer(
        0, events.put, lambda: events.put(None), tls_root / "server", events.put
    )
    try:
        with subprocess.Popen(
            [
                "node",
                str(RUNNER),
                str(compiled_protocol),
                "binary-native",
                str(NODE_MODULES / "typescript/lib/typescript.js"),
                str(PLUGIN / "native.ts"),
                str(PLUGIN / "index.ts"),
            ],
            cwd=ROOT,
            env={
                **os.environ,
                "VENCOVERLAY_TLS_CLIENT": str(tls_root / "client"),
                "VENCOVERLAY_TEST_PORT": str(server.port),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                state = events.get(timeout=10)
                assert isinstance(state, StateMessage)
                key = "stream:example:é"
                assert state.stream == StreamState(key, "2")
                assert events.get(timeout=5) == VideoFrameMessage(
                    key, 1280, 720, b"\x00" + b"\x0a" * (1382400 - 2) + b"\xff"
                )
                assert events.get(timeout=5) == VideoFrameMessage(key, 3, 3, bytes(range(17)))
                for format, size in (
                    ("BGRX", 36),
                    ("BGRA", 36),
                    ("RGBX", 36),
                    ("RGBA", 36),
                    ("NV12", 17),
                    ("I420A", 26),
                ):
                    assert events.get(timeout=5) == VideoFrameMessage(
                        key, 3, 3, bytes(range(size)), format
                    )
                assert events.get(timeout=5) == VideoFrameMessage(
                    key, 2560, 1392, bytes(2560 * 1392 * 4), "BGRX"
                )
                assert events.get(timeout=5) == SpeakingMessage("2", False)
            finally:
                server.close()
                _, stderr = process.communicate(timeout=10)
            assert process.returncode == 0, stderr.decode(errors="replace")
    finally:
        server.close()

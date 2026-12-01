import shutil
import socket
import ssl
import stat
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from scripts import credentials

pytestmark = pytest.mark.skipif(
    shutil.which("openssl") is None, reason="OpenSSL command-line utility required"
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "tls"
    assert credentials.provision(path)
    return path


def contents(root: Path) -> dict[str, bytes]:
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*.pem")}


def test_provision_and_preserve(root: Path) -> None:
    original = contents(root)
    assert set(original) == {
        f"{role}/{name}"
        for role in ("client", "server")
        for name in ("ca.pem", "cert.pem", "key.pem")
    }
    assert original["server/key.pem"] != original["client/key.pem"]
    for path in (root, *root.rglob("*")):
        assert stat.S_IMODE(path.stat().st_mode) == (0o700 if path.is_dir() else 0o600)
    assert not credentials.provision(root)
    assert contents(root) == original
    assert len(list(root.rglob("*"))) == 8


def test_installations_have_unique_trust(root: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    credentials.provision(other)
    assert contents(root)["server/ca.pem"] != contents(other)["server/ca.pem"]
    with pytest.raises(subprocess.CalledProcessError):
        credentials.openssl(
            "verify",
            "-CAfile",
            str(root / "server/ca.pem"),
            "-no-CApath",
            "-no-CAstore",
            str(other / "client/cert.pem"),
        )


@pytest.mark.parametrize("damage", ["missing", "invalid", "wrong-key", "wrong-role"])
def test_repair_rotates_pair(root: Path, damage: str) -> None:
    original = contents(root)
    if damage == "missing":
        (root / "client/key.pem").unlink()
    elif damage == "invalid":
        (root / "server/cert.pem").write_bytes(b"invalid")
    elif damage == "wrong-key":
        (root / "client/key.pem").write_bytes(original["server/key.pem"])
    else:
        for name in ("cert.pem", "key.pem"):
            (root / "client" / name).write_bytes(original[f"server/{name}"])
    assert credentials.provision(root)
    credentials.validate(root)
    assert all(contents(root)[name] != data for name, data in original.items())


def test_renewal(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = contents(root)
    # Move the renewal threshold ahead of the current certificates' expiry.
    monkeypatch.setattr(credentials, "RENEW_DAYS", 366)
    assert credentials.provision(root)
    credentials.validate(root)
    assert contents(root)["client/ca.pem"] != original["client/ca.pem"]


def test_refuse_symlink(root: Path, tmp_path: Path) -> None:
    key = root / "client/key.pem"
    external = tmp_path / "external"
    external.write_bytes(b"untouched")
    key.unlink()
    key.symlink_to(external)
    with pytest.raises(ValueError, match="Unsafe credential file"):
        credentials.provision(root)
    assert external.read_bytes() == b"untouched"


def test_refuse_insecure_permissions(root: Path) -> None:
    key = root / "client/key.pem"
    key.chmod(0o644)
    with pytest.raises(ValueError, match="permissions"):
        credentials.provision(root)
    assert stat.S_IMODE(key.stat().st_mode) == 0o644


def test_generation_failure_preserves_existing(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (root / "client/key.pem").unlink()
    original = contents(root)

    def fail(*_args: str) -> None:
        raise subprocess.CalledProcessError(1, "openssl")

    monkeypatch.setattr(credentials, "openssl", fail)
    with pytest.raises(subprocess.CalledProcessError):
        credentials.provision(root)
    assert contents(root) == original
    assert list(root.parent.iterdir()) == [root]


def test_refuse_symlink_ancestor(root: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(root, target_is_directory=True)
    with pytest.raises(ValueError, match="Symlink"):
        credentials.provision(link / "new")
    assert not (root / "new").exists()


def test_generated_credentials_authenticate(root: Path) -> None:
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for context, role in ((server, "server"), (client, "client")):
        directory = root / role
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(directory / "ca.pem")
        context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
    left, right = socket.socketpair()
    with left, right, ThreadPoolExecutor(max_workers=1) as pool:
        left.settimeout(5)
        right.settimeout(5)

        def receive() -> tuple[str | None, bytes]:
            with server.wrap_socket(left, server_side=True) as connection:
                return connection.version(), connection.recv(1024)

        result = pool.submit(receive)
        with client.wrap_socket(right, server_hostname="127.0.0.1") as connection:
            connection.sendall(b'{"t":"state"}\n')
            assert result.result(timeout=5) == ("TLSv1.3", b'{"t":"state"}\n')

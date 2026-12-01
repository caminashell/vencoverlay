"""Provision installation-specific TLS credentials while both endpoints are stopped."""

import argparse
import os
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.artifacts import require

VALID_DAYS = 365
RENEW_DAYS = 30


def openssl(*args: str) -> None:
    subprocess.run(("openssl", *args), check=True, capture_output=True, timeout=30)


def check_directory(path: Path) -> None:
    require(not path.is_symlink() and path.is_dir(), f"Unsafe credential directory: {path}")
    info = path.stat()
    require(
        info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
        f"Unsafe credential directory permissions: {path}",
    )


def check_file(path: Path) -> None:
    require(not path.is_symlink() and path.is_file(), f"Unsafe credential file: {path}")
    info = path.stat()
    require(
        info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
        f"Unsafe credential file permissions: {path}",
    )


def validate(root: Path, *, minimum_days: int = RENEW_DAYS) -> None:
    """Verify trust, endpoint roles, key pairing, permissions and remaining lifetime."""
    check_directory(root)
    for role in ("server", "client"):
        directory = root / role
        check_directory(directory)
        ca, cert, key = (directory / name for name in ("ca.pem", "cert.pem", "key.pem"))
        for path in (ca, cert, key):
            check_file(path)
        for path in (ca, cert):
            openssl("x509", "-in", str(path), "-noout", "-checkend", str(minimum_days * 86400))
        identity = ("-verify_ip", "127.0.0.1") if role == "server" else ()
        openssl(
            "verify",
            "-CAfile",
            str(ca),
            "-no-CApath",
            "-no-CAstore",
            "-purpose",
            f"ssl{role}",
            *identity,
            str(cert),
        )
        context = ssl.SSLContext(
            ssl.PROTOCOL_TLS_SERVER if role == "server" else ssl.PROTOCOL_TLS_CLIENT
        )
        context.load_cert_chain(cert, key)
    require(
        (root / "server/ca.pem").read_bytes() == (root / "client/ca.pem").read_bytes(),
        "Credential trust roots differ",
    )


def generate(root: Path) -> None:
    """Create a complete credential set in a private, empty directory."""
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        work = Path(temporary)
        ca_key, ca_cert = work / "ca.key", work / "ca.pem"
        openssl(
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:P-256",
            "-noenc",
            "-sha256",
            "-days",
            str(VALID_DAYS),
            "-subj",
            "/CN=VencOverlay Local CA",
            "-addext",
            "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-keyout",
            str(ca_key),
            "-out",
            str(ca_cert),
        )
        for role in ("server", "client"):
            directory = root / role
            directory.mkdir(mode=0o700)
            key, cert = directory / "key.pem", directory / "cert.pem"
            request, extensions = work / f"{role}.csr", work / f"{role}.cnf"
            openssl(
                "req",
                "-new",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:P-256",
                "-noenc",
                "-subj",
                f"/CN=VencOverlay {role}",
                "-keyout",
                str(key),
                "-out",
                str(request),
            )
            extensions.write_text(
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                + f"extendedKeyUsage={role}Auth\n"
                + ("subjectAltName=IP:127.0.0.1\n" if role == "server" else "")
            )
            openssl(
                "x509",
                "-req",
                "-in",
                str(request),
                "-CA",
                str(ca_cert),
                "-CAkey",
                str(ca_key),
                "-set_serial",
                "0x" + os.urandom(16).hex(),
                "-days",
                str(VALID_DAYS),
                "-sha256",
                "-extfile",
                str(extensions),
                "-out",
                str(cert),
            )
            (directory / "ca.pem").write_bytes(ca_cert.read_bytes())
            for path in directory.iterdir():
                path.chmod(0o600)
    validate(root)


def provision(root: Path) -> bool:
    """Preserve valid credentials or rotate the pair; caller holds the launch lock."""
    require(root.is_absolute(), "Credential path must be absolute")
    require(
        not any(path.is_symlink() for path in (root, *root.parents)),
        "Symlink in credential path",
    )
    if root.exists():
        check_directory(root)
        for directory in root.iterdir():
            require(directory.name in {"server", "client"}, "Unexpected credential directory")
            check_directory(directory)
            for path in directory.iterdir():
                require(
                    path.name in {"ca.pem", "cert.pem", "key.pem"}, "Unexpected credential file"
                )
                check_file(path)
        try:
            validate(root, minimum_days=RENEW_DAYS)
        except (ValueError, OSError, subprocess.CalledProcessError):
            pass
        else:
            return False
    root.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(dir=root.parent))
    staging = temporary / "new"
    previous = temporary / "previous"
    try:
        staging.mkdir(mode=0o700)
        generate(staging)
        if root.exists():
            root.rename(previous)
        staging.rename(root)
    finally:
        if previous.exists() and not root.exists():
            previous.rename(root)
        shutil.rmtree(temporary)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    try:
        provision(args.root)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"VencOverlay credentials: {error}", file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()

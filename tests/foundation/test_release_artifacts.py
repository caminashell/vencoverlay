"""Production artifact verification with synthetic compiler output and real Git archives."""

import io
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest

from scripts import native_artifacts, release_licences, release_package, release_sources
from scripts.artifacts import object_dict, object_list, read_json

ROOT = Path(__file__).resolve().parents[2]


def git(checkout: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()


@pytest.fixture
def release_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    for name in release_package.INPUTS - {release_package.NATIVE, native_artifacts.METADATA} | {
        ".gitignore",
        "README.md",
        "uv.lock",
        "build.sh",
        "release.sh",
        "setup.sh",
        "validate.sh",
        "version.sh",
        "docs/release-installation.md",
        "scripts/release_package.py",
        "scripts/release_licences.py",
        "scripts/prerequisites.sh",
        "scripts/frontend.sh",
        "src/vencoverlay/cli.py",
    }:
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, dest)
    (root / "dist").mkdir()
    project = root / "pyproject.toml"
    version = release_package.project_version(project.read_bytes())
    project.write_text(
        project.read_text().replace(f'version = "{version}"', 'version = "0.1.0.dev0"')
    )
    # A synthetic ELF header is sufficient for testing the archive contract;
    # native execution and target checks are separately exercised on Fedora.
    binary = root / release_package.NATIVE
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    header[16:20] = b"\x03\x00\x3e\x00"
    binary.write_bytes(header)
    binary.chmod(0o755)
    # Simulated compiler provenance, not a real Fedora executable.
    build_env = {
        "platform": "linux",
        "architecture": "x86_64",
        "distribution": "fedora",
        "version": "43",
        "libc": "glibc 2.42",
    }
    monkeypatch.setattr(native_artifacts, "build_environment", lambda: build_env)
    (root / native_artifacts.METADATA).write_bytes(
        native_artifacts.metadata(
            binary.read_bytes(), "0.1.0.dev0", native_artifacts.source_hashes(root)
        )
    )
    git(root, "init", "-q")
    git(root, "config", "user.email", "build@example.invalid")
    git(root, "config", "user.name", "Build test")
    git(root, "add", ".")
    git(root, "commit", "--no-gpg-sign", "-qm", "fixture")

    def native_version(path: Path, version: str) -> None:
        assert path == binary
        assert version == "0.1.0.dev0"

    monkeypatch.setattr(release_package.platform, "system", lambda: "Linux")
    monkeypatch.setattr(release_package.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(
        release_package.platform,
        "freedesktop_os_release",
        lambda: {"ID": "fedora", "VERSION_ID": "43"},
    )
    monkeypatch.setattr(release_package, "check_native_version", native_version)
    return root


def test_installation_archive_is_self_contained(release_root: Path, tmp_path: Path) -> None:
    output = release_package.package(release_root)
    assert output.name == "vencoverlay-0.1.0.dev0-fedora-x86_64.tar.gz"
    release_package.verify_package(output)
    with tarfile.open(output, "r:gz") as archive:
        members = archive.getmembers()
        assert len(members) == len(release_package.PAYLOAD) + 2
        archive.extractall(tmp_path / "extracted", filter="data")
    extracted = tmp_path / "extracted" / output.name.removesuffix(".tar.gz")
    assert (extracted / "pyproject.toml").exists()
    for name in release_package.PLUGIN:
        assert (extracted / name).read_bytes() == (release_root / name).read_bytes()
    assert (extracted / "scripts/source-build.mjs").is_file()
    assert (extracted / "scripts/credentials.py").is_file()
    assert not (extracted / "dist/vencoverlay-vencord.zip").exists()
    assert not (extracted / ".git").exists()
    assert (extracted / "install.sh").stat().st_mode & 0o111
    check = subprocess.run(
        ["sha256sum", "-c", "SHA256SUMS"],
        cwd=extracted,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert check.returncode == 0, check.stderr
    for script in ("install.sh", "uninstall.sh"):
        result = subprocess.run(
            ["bash", script, "--help"],
            cwd=extracted,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
    manifest = read_json((extracted / release_package.MANIFEST).read_bytes())
    assert manifest["source_dirty"] is False
    assert manifest["assembly_environment"] == {
        "platform": "linux",
        "distribution": "fedora",
        "version": "43",
        "architecture": "x86_64",
    }
    assert manifest["test_baseline"] == release_package.TEST_BASELINE
    assert object_dict(manifest["native_build"])["version"] == "43"
    with zipfile.ZipFile(extracted / release_package.SOURCE) as archive:
        assert "release.sh" in archive.namelist()
        assert "scripts/credentials.py" in archive.namelist()
        assert "src/vencoverlay/cli.py" in archive.namelist()
        assert not any(name.startswith("dist/") for name in archive.namelist())


@pytest.mark.parametrize("change", ["checksum", "path", "mode", "duplicate", "symlink"])
def test_installation_archive_rejects_tampering(
    release_root: Path, tmp_path: Path, change: str
) -> None:
    output = release_package.package(release_root)
    tampered = tmp_path / "tampered.tar.gz"
    with tarfile.open(output, "r:gz") as original, tarfile.open(tampered, "w:gz") as modified:
        for member in original:
            stream = original.extractfile(member)
            assert stream is not None
            data = stream.read()
            if member.name.endswith("/README.md"):
                if change == "checksum":
                    data = b"modified"
                    member.size = len(data)
                elif change == "path":
                    member.name = "../README.md"
                elif change == "mode":
                    member.mode = 0o777
                elif change == "symlink":
                    member.type = tarfile.SYMTYPE
                    member.linkname = "/etc/passwd"
                    member.size = 0
                elif change == "duplicate":
                    modified.addfile(member, io.BytesIO(data))
            modified.addfile(member, io.BytesIO(data))
    with pytest.raises(ValueError):
        release_package.verify_package(tampered)


def test_release_preserves_previous_archive_on_failure(release_root: Path) -> None:
    output = release_package.package(release_root)
    previous = output.read_bytes()
    with pytest.raises(ValueError, match="Release already exists"):
        release_package.package(release_root)
    (release_root / "plugin/vencoverlay/index.ts").unlink()
    with pytest.raises(ValueError, match="Missing regular file"):
        release_package.package(release_root, replace=True)
    assert output.read_bytes() == previous


def test_release_rejects_incompatible_native_artifact(release_root: Path) -> None:
    (release_root / release_package.NATIVE).write_bytes(b"not ELF")
    with pytest.raises(ValueError, match="Linux x86-64 ELF"):
        release_package.package(release_root)


def test_release_native_version_check(tmp_path: Path) -> None:
    binary = tmp_path / "version-probe"
    binary.write_text('#!/bin/sh\nprintf "%s\\n" "VencOverlay 0.1.0.dev0"\n', encoding="utf-8")
    binary.chmod(0o755)
    release_package.check_native_version(binary, "0.1.0.dev0")
    with pytest.raises(ValueError, match="Native executable version mismatch"):
        release_package.check_native_version(binary, "0.1.0.dev1")


@pytest.mark.parametrize("version", ["43", "44", "45", "rawhide"])
def test_release_accepts_fedora_versions(monkeypatch: pytest.MonkeyPatch, version: str) -> None:
    monkeypatch.setattr(release_package.platform, "system", lambda: "Linux")
    monkeypatch.setattr(release_package.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(
        release_package.platform,
        "freedesktop_os_release",
        lambda: {"ID": "fedora", "VERSION_ID": version},
    )
    assert release_package.check_host()["version"] == version


@pytest.mark.parametrize(
    ("system", "machine", "distribution", "version"),
    [
        ("Linux", "aarch64", "fedora", "44"),
        ("Linux", "x86_64", "ubuntu", "26.04"),
        ("Windows", "x86_64", "fedora", "44"),
        ("Linux", "x86_64", "fedora", ""),
        ("Linux", "x86_64", "fedora", "  "),
    ],
)
def test_release_rejects_invalid_assembly_host(
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    machine: str,
    distribution: str,
    version: str,
) -> None:
    monkeypatch.setattr(release_package.platform, "system", lambda: system)
    monkeypatch.setattr(release_package.platform, "machine", lambda: machine)
    monkeypatch.setattr(
        release_package.platform,
        "freedesktop_os_release",
        lambda: {"ID": distribution, "VERSION_ID": version},
    )
    with pytest.raises(ValueError):
        release_package.check_host()


def test_fedora_44_package_keeps_test_baseline(
    release_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        release_package.platform,
        "freedesktop_os_release",
        lambda: {"ID": "fedora", "VERSION_ID": "44"},
    )
    output = release_package.package(release_root)
    assert output.name == "vencoverlay-0.1.0.dev0-fedora-x86_64.tar.gz"
    with tarfile.open(output, "r:gz") as archive:
        stream = archive.extractfile(f"{output.name.removesuffix('.tar.gz')}/release-manifest.json")
        assert stream is not None
        with stream:
            manifest = read_json(stream.read())
    assert object_dict(manifest["assembly_environment"])["version"] == "44"
    assert object_dict(manifest["test_baseline"])["version"] == "43"
    # Offline archive verification must not depend on the verifier's platform.
    monkeypatch.setattr(release_package.platform, "system", lambda: "Windows")
    release_package.verify_package(output)


@pytest.mark.parametrize("field", ["assembly_environment", "test_baseline"])
def test_release_rejects_inconsistent_platform_metadata(release_root: Path, field: str) -> None:
    output = release_package.package(release_root)
    files: dict[str, bytes] = {}
    with tarfile.open(output, "r:gz") as archive:
        for member in archive:
            stream = archive.extractfile(member)
            assert stream is not None
            with stream:
                files[member.name.split("/", 1)[1]] = stream.read()
    manifest = read_json(files[release_package.MANIFEST])
    metadata = object_dict(manifest[field])
    metadata["distribution"] = "ubuntu"
    manifest[field] = metadata
    files[release_package.MANIFEST] = release_package.json_bytes(manifest)
    files[release_package.SUMS] = release_package.checksum_text(
        {name: data for name, data in files.items() if name != release_package.SUMS}
    )
    with pytest.raises(ValueError):
        release_package.verify_payload(files, output.name.removesuffix(".tar.gz"))


def test_release_rejects_stale_native_source(release_root: Path) -> None:
    source = release_root / "src/vencoverlay/cli.py"
    source.write_bytes(source.read_bytes() + b"\n# changed after build\n")
    with pytest.raises(ValueError, match="different source inputs"):
        release_package.package(release_root)


def test_release_rejects_changed_native_bytes(release_root: Path) -> None:
    binary = release_root / native_artifacts.NATIVE
    binary.write_bytes(binary.read_bytes() + b"extra")
    with pytest.raises(ValueError, match="Native executable checksum mismatch"):
        release_package.package(release_root)


def test_native_probe_requires_graphics_success(
    release_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args[1])
        if args[1] == "--version":
            return subprocess.CompletedProcess(args, 0, "VencOverlay 0.1.0.dev0\n", "")
        return subprocess.CompletedProcess(args, 1, "", "Cannot initialise GTK")

    monkeypatch.setattr(native_artifacts.subprocess, "run", run)
    with pytest.raises(ValueError, match="Cannot initialise GTK"):
        native_artifacts.probe(release_root / native_artifacts.NATIVE, "0.1.0.dev0")
    assert calls == ["--version", "--check-runtime"]


def test_native_probe_success(release_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        stdout = (
            "VencOverlay 0.1.0.dev0"
            if args[1] == "--version"
            else "VencOverlay runtime check passed"
        )
        return subprocess.CompletedProcess(args, 0, stdout + "\n", "")

    monkeypatch.setattr(native_artifacts.subprocess, "run", run)
    native_artifacts.probe(release_root / native_artifacts.NATIVE, "0.1.0.dev0")


def licence_fixture(root: Path) -> bytes:
    binary = (root / release_package.NATIVE).read_bytes()
    files = {
        "native/inventory.json": release_package.json_bytes(
            {
                "executable_sha256": release_package.sha256(binary),
            }
        ),
        "THIRD-PARTY-NOTICES.md": b"Synthetic evidence, pending review.\n",
    }
    files["inventory.json"] = release_package.json_bytes(
        {
            "review": release_licences.REVIEW,
            "native_sha256": release_package.sha256(binary),
            "files": release_package.hashes(files),
        }
    )
    return release_licences.zip_bytes(files)


def test_release_includes_bound_licence_evidence(release_root: Path) -> None:
    data = licence_fixture(release_root)
    evidence = release_root / release_licences.AUDIT
    evidence.parent.mkdir(exist_ok=True)
    evidence.write_bytes(data)
    output = release_package.package(release_root, licences=True)
    release_package.verify_package(output)
    with tarfile.open(output, "r:gz") as archive:
        prefix = output.name.removesuffix(".tar.gz")
        stream = archive.extractfile(f"{prefix}/{release_licences.PACKAGE_AUDIT}")
        assert stream is not None
        with stream:
            assert stream.read() == data
        stream = archive.extractfile(f"{prefix}/{release_package.MANIFEST}")
        assert stream is not None
        with stream:
            assert read_json(stream.read())["licence_review"] == release_licences.REVIEW


def test_licence_evidence_rejects_stale_artifacts(release_root: Path) -> None:
    evidence = licence_fixture(release_root)
    binary = (release_root / release_package.NATIVE).read_bytes()
    with pytest.raises(ValueError, match="Stale native licence evidence"):
        release_licences.verify_evidence(evidence, binary + b"changed")
    files = release_licences.zip_files(evidence)
    files["THIRD-PARTY-NOTICES.md"] = b"changed"
    with pytest.raises(ValueError, match="Licence evidence checksum mismatch"):
        release_licences.verify_evidence(release_licences.zip_bytes(files), binary)


def test_native_licence_report_entries(tmp_path: Path) -> None:
    report = tmp_path / "report.xml"
    report.write_text(
        '<report><module name="gi"/><included_dll name="libgtk.so" '
        'source_path="/usr/lib64/libgtk.so" ignored="no"/>'
        '<included_dll name="ignored.so" ignored="yes"/>'
        '<data_file name="Gtk-3.0.typelib" source="/usr/lib64/Gtk-3.0.typelib"/>'
        "</report>",
        encoding="utf-8",
    )
    assert release_licences.report_entries(report) == [
        ("module", "gi", ""),
        ("included_dll", "libgtk.so", "/usr/lib64/libgtk.so"),
        ("data_file", "Gtk-3.0.typelib", "/usr/lib64/Gtk-3.0.typelib"),
    ]


def test_native_licence_collection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from importlib.metadata import Distribution, PathDistribution

    metadata = tmp_path / "example.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text(
        "Name: example\nVersion: 1.0\nLicense: MIT\n", encoding="utf-8"
    )
    (metadata / "LICENSE").write_text("Synthetic Python notice", encoding="utf-8")
    (metadata / "RECORD").write_text("example.dist-info/LICENSE,,\n", encoding="utf-8")

    def distribution(_name: str) -> Distribution:
        return PathDistribution(metadata)

    library = tmp_path / "libgtk.so"
    library.write_bytes(b"synthetic library")
    licence = tmp_path / "COPYING"
    licence.write_text("Synthetic RPM notice", encoding="utf-8")

    def rpm(*args: str) -> str | None:
        if args[0] == "-qf":
            return "gtk3-3.24-1.fc43.x86_64" if args[-1] == str(library) else None
        if "--licensefiles" in args:
            return str(licence)
        return "LGPL-2.0-or-later\ngtk3-3.24-1.fc43.src.rpm"

    monkeypatch.setattr(release_licences, "distribution", distribution)
    monkeypatch.setattr(release_licences, "rpm", rpm)
    report = tmp_path / "report.xml"
    report.write_text(
        '<report><module name="gi"/>'
        f'<included_dll name="libgtk.so" source_path="{library}"/>'
        '<included_dll name="unresolved.so" source_path="/nonexistent"/></report>',
        encoding="utf-8",
    )
    binary = tmp_path / "binary"
    binary.write_bytes(b"synthetic executable")
    output = tmp_path / "native.zip"
    release_licences.collect_native(report, binary, output)
    files = release_licences.zip_files(output.read_bytes())
    assert files["native/python/PyGObject/LICENSE"] == b"Synthetic Python notice"
    assert files["native/rpm/gtk3-3.24-1.fc43.x86_64/COPYING"] == b"Synthetic RPM notice"
    inventory = read_json(files["native/inventory.json"])
    assert str(library) not in files["native/inventory.json"].decode()
    entries = [object_dict(entry) for entry in object_list(inventory["report_entries"])]
    assert entries[-1]["rpm"] == "unresolved-or-not-rpm"


def test_native_only_release_with_companion_sources(
    release_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = release_root
    binary = (root / release_package.NATIVE).read_bytes()
    source = io.BytesIO()
    with tarfile.open(fileobj=source, mode="w:gz") as archive:
        notice = b"Synthetic source licence"
        info = tarfile.TarInfo("pycairo-1.0/COPYING")
        info.size = len(notice)
        archive.addfile(info, io.BytesIO(notice))
    source_data = source.getvalue()
    (root / "uv.lock").write_text(
        '[[package]]\nname = "pycairo"\nversion = "1.0"\n'
        + 'sdist = { url = "https://files.pythonhosted.org/pycairo-1.0.tar.gz", '
        + f'hash = "sha256:{release_package.sha256(source_data)}" }}\n'
    )
    (root / native_artifacts.METADATA).write_bytes(
        native_artifacts.metadata(binary, "0.1.0.dev0", native_artifacts.source_hashes(root))
    )
    build = root / "build"
    build.mkdir()
    report = build / "compilation-report.xml"
    report.write_bytes(b"synthetic report")
    native = {
        "executable_sha256": release_package.sha256(binary),
        "report_sha256": release_package.sha256(report.read_bytes()),
        "report_entries": [{"kind": "included_dll", "name": "lib", "rpm": "gtk3"}],
        "rpm_packages": {"gtk3": {"rpm_metadata": "LGPL\ngtk3-3.24-1.fc43.src.rpm"}},
        "python_packages": {"pycairo": {"version": "1.0"}},
    }
    (root / release_licences.NATIVE_EVIDENCE).write_bytes(
        release_licences.zip_bytes({"native/inventory.json": release_package.json_bytes(native)})
    )
    evidence = release_licences.audit(root).read_bytes()
    notices = release_licences.zip_files(evidence)["THIRD-PARTY-NOTICES.md"].decode()
    assert "pycairo 1.0: See corresponding source notices" in notices
    assert "gtk3: LGPL" in notices
    assert "licenses/source-asset.json" in notices
    assert "docs/development.md" in notices

    def download(url: str, destination: Path) -> None:
        if url.endswith(".src.rpm"):
            destination.write_bytes(b"synthetic source RPM")
        else:
            assert url.endswith("/pycairo-1.0.tar.gz")
            destination.write_bytes(source_data)

    def verify_rpm(path: Path) -> None:
        assert path.name == "gtk3-3.24-1.fc43.src.rpm"

    monkeypatch.setattr(release_sources, "download", download)
    monkeypatch.setattr(release_sources, "verify_rpm", verify_rpm)
    companion = release_sources.collect(root)
    manifest = release_sources.verify(companion, evidence)
    assert set(object_dict(manifest["downloads"])) == {
        "rpm/gtk3-3.24-1.fc43.src.rpm",
        "python/pycairo-1.0.tar.gz",
    }
    output = release_package.package(root, licences=True, sources=True)
    release_package.verify_package(output)
    with tarfile.open(output, "r:gz") as archive:
        prefix = output.name.removesuffix(".tar.gz")
        assert f"{prefix}/{release_package.SOURCE_INDEX}" in archive.getnames()
        assert f"{prefix}/{release_package.SOURCE_NOTICES}" in archive.getnames()


def test_source_archive_allows_provisioner_not_credentials() -> None:
    assert release_package.source_allowed("scripts/credentials.py")
    assert release_package.source_allowed("tests/foundation/test_credentials.py")
    assert not release_package.source_allowed("scripts/credentials/key.pem")
    assert not release_package.source_allowed("scripts/tls/client/key.pem")
    assert not release_package.source_allowed("scripts/private_key.py")


@pytest.mark.parametrize(
    ("missing", "extra", "error"),
    [
        ("", "", ""),
        ("GstVideo-1.0.typelib", "", "Missing graphics typelibs"),
        ("", '<data_file name="Gtk-4.0.typelib"/>', "Unexpected GTK4"),
        ("", '<included_dll dest_path="libgstreamer-1.0.so.0"/>', "system-provided"),
        ("", '<data_file name="gstreamer-1.0/libgstgtk.so"/>', "system-provided"),
        ("", '<included_dll name="libgstvideo-1.0.so.0" ignored="yes"/>', ""),
    ],
)
def test_verify_graphics_bundle(tmp_path: Path, missing: str, extra: str, error: str) -> None:
    report = tmp_path / "report.xml"
    names = {
        "Gtk-3.0.typelib",
        "Gdk-3.0.typelib",
        "PangoCairo-1.0.typelib",
        "GdkPixbuf-2.0.typelib",
        "Pango-1.0.typelib",
        "Gst-1.0.typelib",
        "GstVideo-1.0.typelib",
    }
    entries = "".join(f'<data_file name="{name}"/>' for name in sorted(names - {missing}))
    report.write_text(f"<report>{entries}{extra}</report>", encoding="utf-8")
    if error:
        with pytest.raises(ValueError, match=error):
            native_artifacts.verify_graphics(report)
    else:
        native_artifacts.verify_graphics(report)

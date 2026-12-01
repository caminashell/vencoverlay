"""Collect build-specific licence evidence; human source/notice review is still required."""

import io
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from importlib.metadata import distribution
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from scripts.artifacts import (
    hashes,
    json_bytes,
    object_dict,
    read_archive,
    read_json,
    require,
    sha256,
    string,
)

NATIVE_EVIDENCE = "build/native-licences.zip"
AUDIT = "build/release-licences.zip"
PACKAGE_AUDIT = "licenses/third-party-evidence.zip"
REVIEW = "pending-human-review"


def notice_name(name: str) -> bool:
    lower = name.lower()
    return lower.startswith(("license", "licence", "copying", "copyright", "notice")) and not (
        lower.endswith((".py", ".pyc", ".j2"))
    )


def safe_name(name: str) -> str:
    require(bool(re.fullmatch(r"[A-Za-z0-9_.+@^-]+", name)), f"Unsafe component name: {name}")
    require(name not in {".", ".."}, "Unsafe component name")
    return name


def add_notice(files: dict[str, bytes], prefix: str, path: Path) -> None:
    if path.is_file() and path.stat().st_size:
        filename = re.sub(r"[^A-Za-z0-9_.+@^-]", "_", path.name)
        name = f"{prefix}/{safe_name(filename)}"
        data = path.read_bytes()
        if name in files and files[name] != data:
            name = f"{prefix}/{sha256(data)[:12]}-{safe_name(filename)}"
        files[name] = data


def zip_bytes(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(files.items()):
            archive.writestr(name, data)
    return out.getvalue()


def zip_files(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return read_archive(archive)


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp) / path.name
        candidate.write_bytes(data)
        os.replace(candidate, path)


def rpm(*args: str) -> str | None:
    if shutil.which("rpm") is None:
        return None
    result = subprocess.run(["rpm", *args], capture_output=True, text=True, check=False, timeout=30)
    return result.stdout.strip() if result.returncode == 0 else None


def report_entries(report: Path) -> list[tuple[str, str, str]]:
    """Retain included entries, not ignored DLL candidates or attempted imports."""
    entries: list[tuple[str, str, str]] = []
    for node in ElementTree.parse(report).iter():
        if node.tag not in {"included_dll", "data_file", "module"}:
            continue
        if node.get("ignored", "no") == "yes":
            continue
        name = node.get("dest_path") or node.get("name") or "(unnamed)"
        source = node.get("source_path") or node.get("source") or node.get("filename") or ""
        entries.append((node.tag, name, source))
    require(any(kind == "module" for kind, _, _ in entries), "No compiled modules in report")
    require(any(kind == "included_dll" for kind, _, _ in entries), "No native DLLs in report")
    return entries


def resolve_source(source: str) -> Path | None:
    for key, value in (
        ("sys.prefix", sys.prefix),
        ("sys.base_prefix", sys.base_prefix),
        ("sys.real_prefix", sys.base_prefix),
    ):
        source = source.replace("${" + key + "}", value)
    path = Path(source)
    return path.resolve() if source and path.is_absolute() and path.is_file() else None


def collect_native(report: Path, binary: Path, output: Path) -> None:
    files: dict[str, bytes] = {}
    python_packages: dict[str, object] = {}
    for name in ("Nuitka", "PyGObject", "pycairo"):
        package = distribution(name)
        prefix = f"native/python/{name}"
        for entry in package.files or ():
            if notice_name(entry.name):
                located = package.locate_file(entry)
                if isinstance(located, Path):
                    add_notice(files, prefix, located)
        python_packages[name] = {
            "version": package.version,
            "licence_expression": package.metadata.get("License-Expression"),
            "declared_licence": package.metadata.get("License"),
            "licence_files": sorted(n for n in files if n.startswith(prefix + "/")),
        }
    entries: list[dict[str, str]] = []
    owners: dict[str, str | None] = {}
    packages: dict[str, object] = {}
    for kind, name, source in report_entries(report):
        owner = None
        path = resolve_source(source)
        if path is not None and kind != "module":
            key = str(path)
            if key not in owners:
                owners[key] = rpm("-qf", "--qf", "%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}", key)
            owner = owners[key]
        # Never expose absolute build paths in a redistributed evidence bundle.
        entries.append(
            {
                "kind": kind,
                "name": PurePosixPath(name).name if name.startswith("/") else name,
                "rpm": owner
                or ("not-queried-module" if kind == "module" else "unresolved-or-not-rpm"),
            }
        )
        if owner and owner not in packages:
            safe_name(owner)
            details = rpm("-q", "--qf", "%{LICENSE}\n%{SOURCERPM}", owner)
            paths = rpm("-q", "--licensefiles", owner)
            prefix = f"native/rpm/{owner}"
            for licence in (paths or "").splitlines():
                add_notice(files, prefix, Path(licence))
            packages[owner] = {
                "rpm_metadata": details,
                "licence_files": sorted(n for n in files if n.startswith(prefix + "/")),
            }
    # CPython includes compiled standard-library modules even when no module is an RPM DLL.
    # Record interpreter and stdlib owners separately from copied library owners.
    interpreter_path = (
        Path(sys.base_prefix) / "bin" / (f"python{sys.version_info.major}.{sys.version_info.minor}")
    )
    interpreter = rpm("-qf", "--qf", "%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}", str(interpreter_path))
    stdlib = rpm(
        "-qf",
        "--qf",
        "%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}",
        str(Path(sysconfig.get_path("stdlib")) / "os.py"),
    )
    for owner in sorted({item for item in (interpreter, stdlib) if item is not None}):
        if owner in packages:
            continue
        safe_name(owner)
        prefix = f"native/rpm/{owner}"
        for licence in (rpm("-q", "--licensefiles", owner) or "").splitlines():
            add_notice(files, prefix, Path(licence))
        packages[owner] = {
            "rpm_metadata": rpm("-q", "--qf", "%{LICENSE}\n%{SOURCERPM}", owner),
            "licence_files": sorted(n for n in files if n.startswith(prefix + "/")),
        }
    files["native/inventory.json"] = json_bytes(
        {
            "executable_sha256": sha256(binary.read_bytes()),
            "report_sha256": sha256(report.read_bytes()),
            "python_version": sys.version.split()[0],
            "interpreter_rpm": interpreter,
            "stdlib_rpm": stdlib,
            "python_packages": python_packages,
            "report_entries": entries,
            "rpm_packages": packages,
            "review": REVIEW,
        }
    )
    write_atomic(output, zip_bytes(files))


def verify_evidence(data: bytes, binary: bytes) -> None:
    files = zip_files(data)
    manifest = read_json(files.pop("inventory.json"))
    require(manifest.get("review") == REVIEW, "Invalid licence evidence status")
    require(manifest.get("native_sha256") == sha256(binary), "Stale native licence evidence")
    require(manifest.get("files") == hashes(files), "Licence evidence checksum mismatch")
    require(
        all(n.startswith("native/") or n == "THIRD-PARTY-NOTICES.md" for n in files),
        "Unexpected non-native licence evidence",
    )
    require(
        {"native/inventory.json", "THIRD-PARTY-NOTICES.md"} <= set(files),
        "Incomplete licence evidence",
    )
    require(
        read_json(files["native/inventory.json"]).get("executable_sha256") == sha256(binary),
        "Native inventory mismatch",
    )


def third_party_notices(native: dict[str, object]) -> bytes:
    lines = [
        "# Third-party notices and corresponding source",
        "",
        "VencOverlay includes native components under their respective licences. "
        "Vencord and its frontend dependencies are built locally, not bundled.",
        "",
        "## Python components and build runtime",
        "",
    ]
    for name, raw in sorted(object_dict(native["python_packages"]).items()):
        component = object_dict(raw)
        declared = component.get("licence_expression") or component.get("declared_licence")
        licence = (
            " ".join(line.strip() for line in declared.strip().splitlines()[:2]).strip()
            if isinstance(declared, str) and declared.strip()
            else "See corresponding source notices"
        )
        lines.append(f"- {name} {component['version']}: {licence}")
    lines.extend(
        [
            "",
            "Nuitka's runtime exception accompanies its licence in native/python/Nuitka/.",
            "Full Python licence metadata and notice paths are in native/inventory.json. "
            "For releases with companion sources, additional notices "
            "are in licenses/source-notices.zip.",
            "",
            "## Fedora native components",
            "",
            "The following licence expressions are Fedora package metadata, not a claim "
            "that every licence applies to every bundled file.",
            "",
        ]
    )
    for name, raw in sorted(object_dict(native["rpm_packages"]).items()):
        metadata = object_dict(raw).get("rpm_metadata")
        licence = string(metadata).splitlines()[0] if metadata else "Unresolved licence metadata"
        lines.append(f"- {name}: {licence}")
    lines.extend(
        [
            "",
            "The original collected licence texts are under native/rpm/ and native/python/. "
            "See native/inventory.json for component identities, "
            "source RPM names and notice paths.",
            "",
            "## Source and modification",
            "",
            "Obtain the matching third-party source archive alongside the installation archive "
            "at https://github.com/caminashell/vencoverlay/releases. Its exact filename and "
            "checksum are in licenses/source-asset.json in the installation archive.",
            "The project source and build instructions are in source/vencoverlay-source.zip; "
            "see docs/development.md for rebuilding with modified dependencies. "
            "You may modify the libraries and debug those modifications under their licences.",
            "",
            "These notices do not certify compliance. Publication requires review of exact "
            "corresponding sources, licence texts and applicable "
            "replacement or rebuild requirements.",
            "",
        ]
    )
    return "\n".join(lines).encode()


def audit(root: Path) -> Path:
    binary = (root / "dist/vencoverlay").read_bytes()
    files = zip_files((root / NATIVE_EVIDENCE).read_bytes())
    native = read_json(files["native/inventory.json"])
    require(native.get("executable_sha256") == sha256(binary), "Stale native evidence; rebuild")
    require(
        native.get("report_sha256") == sha256((root / "build/compilation-report.xml").read_bytes()),
        "Stale compilation report; rebuild",
    )
    files["THIRD-PARTY-NOTICES.md"] = third_party_notices(native)
    files["inventory.json"] = json_bytes(
        {
            "review": REVIEW,
            "native_sha256": sha256(binary),
            "files": hashes(files),
        }
    )
    data = zip_bytes(files)
    verify_evidence(data, binary)
    output = root / AUDIT
    write_atomic(output, data)
    print(f"Licence evidence: {output}")
    print("Human notice and corresponding-source review remains required. Do not publish yet.")
    return output


def main() -> None:
    action, *args = sys.argv[1:]
    if action == "native" and len(args) == 3:
        collect_native(*(Path(arg) for arg in args))
    elif action == "audit" and not args:
        audit(Path(__file__).resolve().parents[1])
    else:
        raise SystemExit("Internal licence evidence command")


if __name__ == "__main__":
    main()

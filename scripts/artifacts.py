"""Shared artifact validation and checksum helpers."""

import hashlib
import json
import re
import tomllib
import zipfile
from pathlib import Path, PurePosixPath
from typing import cast


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def object_dict(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return {string(key): item for key, item in cast(dict[object, object], value).items()}


def object_list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError("Expected a JSON array")
    return cast(list[object], value)


def string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("Expected a string")
    return value


def read_json(data: bytes) -> dict[str, object]:
    value: object = json.loads(data)
    return object_dict(value)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def hashes(files: dict[str, bytes]) -> dict[str, dict[str, str | int]]:
    return {
        name: {"sha256": sha256(data), "bytes": len(data)} for name, data in sorted(files.items())
    }


def read_archive(archive: zipfile.ZipFile) -> dict[str, bytes]:
    names = archive.namelist()
    require(len(names) == len(set(names)), "Duplicate archive entries")
    for info in archive.infolist():
        path = PurePosixPath(info.filename)
        require(
            not path.is_absolute()
            and ".." not in path.parts
            and "\\" not in info.filename
            and path.as_posix() == info.filename,
            f"Unsafe archive path: {info.filename}",
        )
        require(
            (info.external_attr >> 16) & 0o170000 != 0o120000,
            f"Symlink archive entry: {info.filename}",
        )
    return {info.filename: archive.read(info) for info in archive.infolist() if not info.is_dir()}


def stamp_plugin_version(project: Path, target: Path) -> None:
    with project.open("rb") as stream:
        version = string(object_dict(tomllib.load(stream)["project"])["version"])
    require(
        re.fullmatch(r"[0-9][0-9A-Za-z.+!-]{0,63}", version) is not None,
        "Invalid plugin version",
    )
    index = target / "index.ts"
    source = index.read_text(encoding="utf-8")
    marker = "__VENCOVERLAY_VERSION__"
    require(source.count(marker) == 1, "Expected one plugin version marker")
    index.write_text(source.replace(marker, version), encoding="utf-8")

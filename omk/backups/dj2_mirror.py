"""Publish an immutable inventory of verified Restic ciphertext for the SSH reader."""

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from omk.backups.backup_archive import MAX_MANIFEST_BYTES, SHA256, regular_file
from omk.backups.backup_store import _directory, _json_bytes, _lock, _sync_directory

_MEMBER = re.compile(
    rf"(?:keys|index|snapshots)/{SHA256.pattern}|data/([0-9a-f]{{2}})/\1[0-9a-f]{{62}}"
)
_REQUEST = re.compile(
    rf"restic-(list|get|complete) ({SHA256.pattern})(?: ({SHA256.pattern}))?"
)


def _write(path: Path, value: dict) -> None:
    fd, filename = tempfile.mkstemp(dir=path.parent, prefix=".mirror-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(_json_bytes(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, path)
        _sync_directory(path.parent)
    finally:
        Path(filename).unlink(missing_ok=True)


def _path(repo: Path, name: str) -> Path:
    if name != "config" and not _MEMBER.fullmatch(name):
        raise ValueError("Invalid Restic object")
    path = repo / name
    _directory(path.parent)
    maximum = 1024**2 if name == "config" else 1024**3
    if not 0 < regular_file(path) <= maximum or path.stat().st_nlink != 1:
        raise ValueError("Unexpected Restic object type or size")
    return path


def publish_generation(folder: Path, ids: Sequence[str]) -> None:
    """Atomically expose only the writer's verified snapshot set under its lock."""
    repo = folder / "repo"
    _directory(repo)
    files = {}
    total = 0
    for part in ("config", "keys", "index", "snapshots", "data"):
        root = repo / part
        if part != "config":
            _directory(root)
        paths = (root,) if part == "config" else root.rglob("*")
        for path in paths:
            if path.is_dir():
                _directory(path)
                continue
            name = path.relative_to(repo).as_posix()
            size = _path(repo, name).stat().st_size
            total += size
            if len(files) >= 16_384 or total > 128 * 1024**3:
                raise ValueError("Oversized Restic mirror")
            # Restic names immutable objects by SHA-256 of their stored bytes.
            # The receiver verifies these hashes independently, including config.
            digest = (
                hashlib.sha256(path.read_bytes()).hexdigest()
                if name == "config"
                else path.name
            )
            files[name] = {"bytes": size, "sha256": digest}
    snapshots = {name.split("/")[1] for name in files if name.startswith("snapshots/")}
    if not ids or snapshots != set(ids) or len(snapshots) != len(ids):
        raise ValueError("Restic snapshots differ from committed set")
    if not all(
        any(name.startswith(k + "/") for name in files)
        for k in ("data", "keys", "index")
    ):
        raise ValueError("Incomplete Restic repository")
    _write(
        folder / "mirror.json",
        {"schema": 1, "snapshot": ids[-1], "files": files},
    )


def _object(folder: Path, data: dict, digest: str) -> BinaryIO:
    for name, info in data["files"].items():
        if info["sha256"] == digest:
            path = _path(folder / "repo", name)
            if path.stat().st_size != info["bytes"]:
                raise ValueError("Restic object changed")
            return path.open("rb")
    raise ValueError("Unknown Restic object")


def export(folder: Path, request: str, output: BinaryIO) -> None:
    """Serve pinned generations without holding a lock during the SSH transfer."""
    _directory(folder)
    with _lock(folder, read_only=True):
        marker = folder / "mirror.json"
        if regular_file(marker) > MAX_MANIFEST_BYTES or marker.stat().st_nlink != 1:
            raise ValueError("Invalid Restic marker")
        raw = marker.read_bytes()
        generation = hashlib.sha256(raw).hexdigest()
        stream = None
        if request == "restic-head":
            response = (generation + "\n").encode()
        else:
            match = _REQUEST.fullmatch(request)
            if (
                not match
                or match[2] != generation
                or (match[1] == "get") != bool(match[3])
            ):
                raise ValueError("Invalid or outdated Restic request")
            response = raw
            if match[1] == "get":
                stream = _object(folder, json.loads(raw), match[3])
            elif match[1] == "complete":
                _write(
                    folder / "mirror-received.json",
                    {
                        "time": datetime.now(UTC).isoformat(timespec="seconds"),
                        "stage": "complete",
                        "generation": generation,
                        "snapshot": json.loads(raw)["snapshot"],
                    },
                )
                return
    if stream is None:
        output.write(response)
    else:
        with stream:
            shutil.copyfileobj(stream, output, length=1024**2)

"""Synthetic owner-only captures and a controllable local restic process."""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from omk.backups import dj2_restic as dj
from omk.backups.offsite_process import OffsiteError


def _pin(root, monkeypatch):
    binary = root / "binary"
    binary.write_bytes(b"test tool")
    binary.chmod(0o500)
    pin = {
        "name": "restic",
        "binary_bytes": binary.stat().st_size,
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
    }
    settings = root / "tools.json"
    settings.write_text(json.dumps({"restic_version": "0.19.1", "artifacts": [pin]}))
    monkeypatch.setattr(dj, "BINARY", binary)
    monkeypatch.setattr(dj, "PINS", settings)
    return binary


@pytest.fixture
def dj2_repository(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    folder = root / "restic"
    source = root / "snapshot-input"
    world = source / dj.WORLD
    for path in (folder, folder / "repo", folder / "repo/locks", source, world):
        path.mkdir(mode=0o700)
    key = folder / "key"
    key.write_bytes(b"a" * 64 + b"\n")
    key.chmod(0o600)
    (world / "level.dat").write_bytes(b"synthetic level")
    binary = _pin(root, monkeypatch)
    lab = SimpleNamespace(
        folder=folder,
        source=source,
        key=key,
        binary=binary,
        root=root,
        world=world,
        calls=[],
        snapshots={},
        images={},
        fail=None,
        actual=b"synthetic level",
        last=0,
        generation=[],
        free=80 * dj.GIB,
        repository="d" * 64,
    )
    monkeypatch.setattr(
        dj.shutil, "disk_usage", lambda _: SimpleNamespace(free=lab.free)
    )

    def capture():
        return dj.inventory(world, world_name=dj.WORLD, **dj.OPTIONS)

    lab.publish = lambda: dj.publish(folder, source, capture())

    def mirror(_folder, ids):
        if lab.fail == "mirror":
            raise ValueError("publication failed")
        lab.generation = list(ids)

    monkeypatch.setattr("omk.backups.dj2_mirror.publish_generation", mirror)

    def invoke(cmd, **kwargs):
        assert cmd[:8] == [
            str(lab.binary),
            "--quiet",
            "--json",
            "--no-cache",
            "--repo",
            str(folder / "repo"),
            "--password-file",
            str(key),
        ]
        assert kwargs["timeout"] == 720
        assert not any(key.startswith("RESTIC_") for key in kwargs["environment"])
        os.fstat(kwargs["inherited"][0])
        op, *args = cmd[8:]
        lab.calls.append(op)
        if op == lab.fail:
            raise OffsiteError("test process failed")
        if op == "cat":
            return json.dumps({"id": lab.repository, "version": 2}).encode()
        if op == "snapshots":
            return json.dumps(list(lab.snapshots.values())).encode()
        if op == "backup":
            lab.last += 1
            sid = f"{lab.last:064x}"
            assert args[0] == "--force" and kwargs["directory"] == source
            roots = [source / name for name in args[args.index("--tag") + 2 :]]
            image = {
                path.relative_to(source).as_posix(): path.read_bytes()
                for tree in roots
                for path in tree.rglob("*")
                if path.is_file()
            }
            lab.images[sid] = image
            lab.snapshots[sid] = {
                "id": sid,
                "tags": [args[args.index("--tag") + 1]],
                "hostname": args[args.index("--host") + 1],
                "paths": sorted(str(path) for path in roots),
            }
            if lab.fail == "partial":
                raise OffsiteError("exit 3")
            return json.dumps(
                {
                    "message_type": "summary",
                    "snapshot_id": sid,
                    "total_bytes_processed": sum(map(len, image.values())),
                    "total_files_processed": len(image),
                }
            ).encode()
        if op == "restore":
            for name, data in lab.images[args[0]].items():
                dest = Path(args[2]) / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(
                    lab.actual if name == dj.WORLD + "/level.dat" else data
                )
        if op == "forget":
            for item in args:
                del lab.snapshots[item]
        if op == "check":
            assert args == ["--read-data"]
            return b'{"message_type":"summary","num_errors":0}'
        assert op in {"restore", "forget", "unlock", "prune"}
        return b""

    monkeypatch.setattr(dj, "bounded", invoke)
    return lab


UTILITIES = "plugins/data/omkality-utilities"


def pumpkin_files(lab, names):
    """Create an independent Pumpkin capture with the requested utility files."""
    world = lab.world.rename(lab.source / "world")
    files = dj.inventory(world, world_name="world", **dj.OPTIONS)
    for name in names:
        relative = f"{UTILITIES}/{name}"
        path = lab.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        data = name.encode()
        path.write_bytes(data)
        files[relative] = {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return files

"""Generate disposable content-addressed ciphertext and restricted SSH responses."""

import hashlib
import io
import json
import subprocess
from types import SimpleNamespace

import pytest

from deploy.offsite import pull_hourly_windows as receiver
from omk.backups import dj2_mirror


@pytest.fixture
def mirror(tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp("m")
    folder = tmp_path.resolve() / "vps"
    repo = folder / "repo"
    (repo / "locks").mkdir(parents=True)
    (repo / "locks/no-transfer").write_bytes(b"private session")
    (repo / "config").write_bytes(b"config")
    (folder / "lock").write_bytes(b"0")
    (folder / "key").write_bytes(b"not-for-the-receiver")
    payload = b"daily synthetic ZIP"
    archive = {
        "snapshot": "snapshot-" + "0" * 32,
        "time": "2026-02-01T04:00:00+03:00",
        "sequence": 1,
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
    }

    def put(part, raw):
        digest = hashlib.sha256(raw).hexdigest()
        parent = repo / part
        if part == "data":
            parent /= digest[:2]
        parent.mkdir(parents=True, exist_ok=True)
        (parent / digest).write_bytes(raw)
        return digest

    args = SimpleNamespace(destination=tmp_path.resolve() / "pc")
    lab = SimpleNamespace(
        folder=folder,
        repo=repo,
        root=args.destination / "restic",
        args=args,
        put=put,
        archive=archive,
        commands=[],
        block=set(),
        corrupt=False,
        ids=[],
    )

    def add_snapshot():
        sid = put("snapshots", f"snapshot-{len(lab.ids)}".encode())
        lab.ids.append(sid)
        dj2_mirror.publish_generation(folder, lab.ids)
        lab.generation = hashlib.sha256(
            (folder / "mirror.json").read_bytes()
        ).hexdigest()

    def remote(args, request, *, output=subprocess.PIPE, timeout=20):
        assert len(request) <= 190 and "\n" not in request
        lab.commands.append(request)
        verb = request.split()[0]
        if verb in lab.block:
            raise OSError("receiver offline")
        if verb == "list":
            return json.dumps([archive]).encode()
        if verb == "get":
            output.write(payload)
        if verb.startswith("restic-"):
            if verb == "restic-get" and lab.corrupt:
                output.write(b"bad")
                return None
            stream = io.BytesIO() if output is subprocess.PIPE else output
            dj2_mirror.export(folder, request, stream)
            return stream.getvalue() if output is subprocess.PIPE else None
        return None

    monkeypatch.setattr(receiver, "_remote", remote)
    lab.add_snapshot = add_snapshot
    lab.remote = remote
    lab.data_id = put("data", b"pack")
    put("keys", b"wrapped repository key")
    put("index", b"index")
    add_snapshot()
    return lab

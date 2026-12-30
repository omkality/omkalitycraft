"""End-to-end simulation of the standalone Windows pull and restricted VPS export."""

import hashlib
import io
import json
import os

import pytest

from deploy.offsite import pull_hourly_windows as client
from omk.backups import dj2_mirror
from omk.backups.backup_store import _lock
from tests.fixtures.unit.backups.dj2_mirror import mirror

__all__ = ["mirror"]


def test_reconnect_receives_both_and_does_not_repeat_payload(mirror):
    mirror.block = {"list", "restic-head"}
    offline = client._pull(mirror.args, [])
    assert not offline["ok"] and not offline["restic"]["ok"] and not offline["zip_ok"]
    assert set(mirror.commands) == mirror.block
    assert not (mirror.folder / "mirror-received.json").exists()
    mirror.block.clear()
    result = client._pull(mirror.args, offline["received"])
    assert result["ok"] and result["received"] == [mirror.archive["snapshot"]]
    assert (mirror.args.destination / result["received"][0] / "archive.zip").is_file()
    gen = mirror.generation
    assert result["restic"] == {"ok": True, "generation": gen}
    assert (mirror.root / "CURRENT").read_text().strip() == gen
    receipt = json.loads((mirror.folder / "mirror-received.json").read_bytes())
    assert receipt["snapshot"] == mirror.ids[-1] and receipt["generation"] == gen
    repo = mirror.root / gen / "repo"
    assert not list((repo / "locks").iterdir()) and not (repo / "key").exists()
    assert not any(
        b"not-for-the-receiver" in p.read_bytes()
        for p in repo.rglob("*")
        if p.is_file()
    )
    mirror.commands.clear()
    assert client._pull(mirror.args, result["received"])["ok"]
    assert mirror.commands == ["restic-head", "list"]


def test_bad_delivery_never_replaces_previous_or_blocks_daily(mirror):
    old = client.sync_restic(mirror.args)
    mirror.add_snapshot()
    mirror.corrupt = True
    failed = client._pull(mirror.args, [])
    assert failed["zip_ok"] and not failed["restic"]["ok"]
    assert (mirror.root / "CURRENT").read_text().strip() == old
    assert (mirror.root / old / "repo/config").read_bytes() == b"config"
    mirror.block = {"list"}
    mirror.corrupt = False
    mirror.commands.clear()
    recovered = client._pull(mirror.args, failed["received"])
    assert recovered["restic"]["ok"] and not recovered["zip_ok"]
    assert not (mirror.root / old).exists()
    assert [s for s in mirror.commands if s.startswith("restic-get ")] == [
        f"restic-get {mirror.generation} {mirror.ids[-1]}"
    ]


def test_mid_pull_rotation_preserves_verified_objects(mirror, monkeypatch):
    start = client.sync_restic(mirror.args)
    new_pack = mirror.put("data", b"new encrypted pack")
    mirror.add_snapshot()

    def rotate(*args, **kwargs):
        if args[1] == "restic-head" and mirror.commands.count("restic-head") == 3:
            mirror.add_snapshot()
        return mirror.remote(*args, **kwargs)

    monkeypatch.setattr(client, "_remote", rotate)
    with pytest.raises(ValueError, match="rotated"):
        client.sync_restic(mirror.args)
    assert (mirror.root / "CURRENT").read_text().strip() == start
    mirror.commands.clear()
    assert client.sync_restic(mirror.args) == mirror.generation
    assert not any(request.endswith(new_pack) for request in mirror.commands)


def test_restic_repair_and_copy_when_hardlinks_are_unavailable(mirror, monkeypatch):
    gen = client.sync_restic(mirror.args)
    (mirror.root / gen / "repo/config").write_bytes(b"broken!")
    mirror.commands.clear()
    assert client.sync_restic(mirror.args) == gen
    assert (mirror.root / gen / "repo/config").read_bytes() == b"config"

    def unsupported(*_):
        raise OSError("filesystem has no hardlinks")

    monkeypatch.setattr(os, "link", unsupported)
    mirror.add_snapshot()
    assert client.sync_restic(mirror.args) == mirror.generation
    assert (mirror.root / mirror.generation / "repo/config").read_bytes() == b"config"


def test_rejects_unconfirmed_objects_and_no_lock_during_network(mirror):
    gen = mirror.generation
    secret = hashlib.sha256((mirror.folder / "key").read_bytes()).hexdigest()
    for request in (
        "restic-get ../key",
        f"restic-get {gen} {secret}",
        f"restic-get {gen}",
        f"restic-head {gen}",
        f"restic-complete {gen} {secret}",
        f"restic-list {'0' * 64}",
    ):
        with pytest.raises(ValueError):
            dj2_mirror.export(mirror.folder, request, io.BytesIO())
    mirror.put("snapshots", b"uncommitted")
    with pytest.raises(ValueError, match="committed"):
        dj2_mirror.publish_generation(mirror.folder, mirror.ids)
    assert mirror.remote(mirror.args, "restic-head").strip().decode() == gen

    class Probe(io.BytesIO):
        def write(self, payload):
            with _lock(mirror.folder):
                return super().write(payload)

    output = Probe()
    dj2_mirror.export(mirror.folder, f"restic-get {gen} {mirror.data_id}", output)
    assert output.getvalue() == b"pack"


@pytest.mark.parametrize(
    "name",
    ["../key", "locks/lock", "data/aa/" + "f" * 64, "keys/C:cfg", "index/" + "0" * 63],
)
def test_bad_manifest_paths_are_rejected(mirror, name):
    manifest = json.loads((mirror.folder / "mirror.json").read_bytes())
    manifest["files"][name] = manifest["files"]["config"]
    raw = json.dumps(manifest).encode()
    with pytest.raises(ValueError):
        client._manifest(raw, hashlib.sha256(raw).hexdigest())


@pytest.mark.skipif(os.name == "nt", reason="symbolic link creation is not guaranteed")
def test_linked_source_or_destination_is_rejected(mirror):
    target = mirror.repo / "config"
    target.unlink()
    target.symlink_to(mirror.folder / "key")
    with pytest.raises(ValueError):
        dj2_mirror.publish_generation(mirror.folder, mirror.ids)
    mirror.args.destination.mkdir()
    mirror.root.symlink_to(mirror.folder, target_is_directory=True)
    with pytest.raises(ValueError):
        client.sync_restic(mirror.args)


def test_unexpected_object_not_attested_or_deleted(mirror):
    gen = client.sync_restic(mirror.args)
    stray = mirror.root / gen / "repo/snapshots" / ("a" * 64)
    stray.write_bytes(b"uncommitted")
    mirror.commands.clear()
    with pytest.raises(ValueError, match="Unexpected local"):
        client.sync_restic(mirror.args)
    assert stray.read_bytes() == b"uncommitted"
    assert not any(c.startswith("restic-complete ") for c in mirror.commands)


def test_locked_previous_generation_is_not_retired(mirror):
    gen = client.sync_restic(mirror.args)
    lock = mirror.root / gen / "repo/locks/active"
    lock.touch()
    mirror.add_snapshot()
    client.sync_restic(mirror.args)
    assert (mirror.root / gen / "repo/config").is_file()
    lock.unlink()
    client.sync_restic(mirror.args)
    assert not (mirror.root / gen).exists()

"""Verified retention is based on the ledger, not the last 13 raw IDs."""

import json
import os

import pytest

from omk.backups import dj2_restic as dj
from omk.backups.backup_store import _lock
from omk.backups.offsite_process import OffsiteError
from tests.fixtures.unit.backups.dj2_restic import dj2_repository

__all__ = ["dj2_repository"]

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Linux publisher")


def test_proof_rotation_and_restore(dj2_repository):
    lab = dj2_repository
    ids = [lab.publish()["id"] for _ in range(24)]
    assert list(lab.snapshots) == lab.generation == ids[-13:]
    assert lab.calls.count("check") == 4
    assert lab.calls.count("prune") == 1
    assert lab.calls.count("forget") == 11
    destination = lab.root / "manual"
    result = dj.restore(lab.folder, ids[-13], destination)
    assert result == {"count": 13, "bytes": len(lab.actual), "id": ids[-13]}
    assert (destination / dj.WORLD / "level.dat").read_bytes() == lab.actual
    with pytest.raises(ValueError, match="exists"):
        dj.restore(lab.folder, ids[-1], destination)
    with pytest.raises(ValueError, match="ledger"):
        dj.restore(lab.folder, ids[0], lab.root / "missing")
    with pytest.raises(ValueError, match="full DJ2"):
        dj.restore(lab.folder, "latest", lab.root / "unsafe")
    lab.actual = b"wrong content"
    with pytest.raises(ValueError, match="differs"):
        dj.restore(lab.folder, ids[-1], lab.root / "bad")
    assert not (lab.root / "bad").exists()


@pytest.mark.parametrize("failure", ["partial", "restore", "mismatch"])
def test_failed_capture_is_not_a_generation(dj2_repository, failure):
    lab = dj2_repository
    ids = [lab.publish()["id"] for _ in range(13)]
    lab.fail = failure
    if failure == "mismatch":
        lab.actual = b"corruption"
    with pytest.raises((OffsiteError, ValueError)):
        lab.publish()
    assert lab.generation == ids
    assert len(lab.snapshots) == 14
    assert "forget" not in lab.calls
    assert dj.initialize(lab.folder)["kept"] == ids
    lab.fail = None
    lab.actual = b"synthetic level"
    newest = lab.publish()
    assert newest["count"] == 13
    assert list(lab.snapshots) == lab.generation == [*ids[1:], newest["id"]]


def test_crash_after_proof_before_forget(dj2_repository):
    lab = dj2_repository
    ids = [lab.publish()["id"] for _ in range(13)]
    lab.fail = "forget"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert list(lab.snapshots)[:-1] == lab.generation == ids
    verified = dj.initialize(lab.folder)["kept"]
    assert verified == list(lab.snapshots)[-13:]
    lab.fail = None
    newest = lab.publish()
    assert list(lab.snapshots) == [*verified[1:], newest["id"]]


def test_no_adoption_or_foreign_retirement(dj2_repository):
    lab = dj2_repository
    first = lab.publish()["id"]
    lab.snapshots["f" * 64] = {**lab.snapshots[first], "id": "f" * 64}
    with pytest.raises(ValueError, match="unrecognized"):
        lab.publish()
    assert "forget" not in lab.calls and lab.calls.count("backup") == 1
    (lab.folder / "ledger.json").unlink()
    with pytest.raises(ValueError, match="Unowned"):
        lab.publish()


def test_cannot_prune_through_lost_copy_or_replaced_repo(dj2_repository):
    lab = dj2_repository
    first = lab.publish()["id"]
    lab.repository = "e" * 64
    with pytest.raises(ValueError, match="ledger"):
        lab.publish()
    lab.repository = "d" * 64
    del lab.snapshots[first]
    with pytest.raises(ValueError, match="Missing"):
        lab.publish()
    assert "forget" not in lab.calls and lab.calls.count("backup") == 1


def test_key_binary_and_reserve_before_publication(dj2_repository):
    lab = dj2_repository
    lab.free = 16 * dj.GIB
    with pytest.raises(OSError, match="reserve"):
        lab.publish()
    lab.free = 80 * dj.GIB
    lab.key.chmod(0o644)
    with pytest.raises(ValueError, match="password"):
        lab.publish()
    lab.key.chmod(0o600)
    lab.binary.chmod(0o700)
    lab.binary.write_bytes(b"bad tools")
    with pytest.raises(ValueError, match="digest"):
        lab.publish()
    lab.key.unlink()
    with pytest.raises(OSError):
        lab.publish()
    assert not lab.key.exists()
    assert not lab.calls


def test_check_error_and_mirror_outage(dj2_repository):
    lab = dj2_repository
    lab.fail = "check"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert not lab.generation
    assert len(lab.snapshots) == 1
    assert not dj.initialize(lab.folder)["kept"]
    with pytest.raises(OffsiteError):
        lab.publish()
    assert "forget" not in lab.calls and not lab.generation
    lab.fail = "mirror"
    result = lab.publish()
    assert not result["mirror_ready"]
    assert len(dj.initialize(lab.folder)["kept"]) == 1


def test_bad_old_data_fences_rotation_until_full_check_succeeds(
    dj2_repository, monkeypatch
):
    lab = dj2_repository
    monkeypatch.setattr(dj, "RETENTION", 2)
    monkeypatch.setattr(dj, "CHECK_INTERVAL", 3)
    ids = [lab.publish()["id"] for _ in range(2)]
    lab.fail = "check"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert lab.generation == ids and "forget" not in lab.calls
    assert dj.initialize(lab.folder)["kept"] == ids
    lab.fail = None
    assert lab.publish()["count"] == 2
    assert list(lab.snapshots) == lab.generation
    assert lab.calls.count("prune") == 1


def test_post_prune_error_blocks_export_and_next_rotation(dj2_repository, monkeypatch):
    lab = dj2_repository
    monkeypatch.setattr(dj, "RETENTION", 2)
    monkeypatch.setattr(dj, "CHECK_INTERVAL", 3)
    ids = [lab.publish()["id"] for _ in range(2)]
    lab.fail = "prune"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert lab.generation == ids and dj.initialize(lab.folder)["needs_check"]
    lab.fail = "check"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert lab.calls.count("backup") == 3 and lab.calls.count("forget") == 1
    assert lab.generation == ids
    lab.fail = None
    assert lab.publish()["count"] == 2
    assert not dj.initialize(lab.folder)["needs_check"]


def test_posix_lock_is_acquired_before_work(dj2_repository, monkeypatch):
    lab = dj2_repository
    dj.initialize(lab.folder)
    calls = list(lab.calls)
    pauses = []
    monkeypatch.setattr(dj.time, "sleep", pauses.append)
    with _lock(lab.folder, read_only=True), pytest.raises(BlockingIOError):
        lab.publish()
    assert pauses == [0.2] * 20
    assert lab.calls == calls
    assert lab.publish()["count"] == 1


def test_links_and_wrong_world_fail_early(dj2_repository):
    lab = dj2_repository
    (lab.source / "other").mkdir()
    with pytest.raises(ValueError, match="staged"):
        lab.publish()
    (lab.source / "other").rmdir()
    (lab.folder / "key").rename(lab.root / "secret")
    (lab.folder / "key").symlink_to(lab.root / "secret")
    with pytest.raises(ValueError, match="ordinary"):
        lab.publish()
    assert not lab.calls


def test_slot_proof_cannot_be_substituted(dj2_repository):
    lab = dj2_repository
    lab.publish()
    path = lab.folder / "ledger.json"
    d = json.loads(path.read_bytes())
    d["kept"].append(d["kept"][0])
    path.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="ledger"):
        lab.publish()

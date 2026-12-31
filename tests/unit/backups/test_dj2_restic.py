"""Verified retention is based on the ledger, not the last 13 raw IDs."""

import json
import os

import pytest

from omk.backups import dj2_restic as dj
from omk.backups.backup_store import _lock
from omk.backups.offsite_process import OffsiteError
from tests.fixtures.unit.backups.dj2_restic import (
    UTILITIES,
    dj2_repository,
    pumpkin_files,
)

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


def _policy(lab, keep):
    path = lab.folder / "retention.json"
    path.write_text(json.dumps({"schema": 1, "keep": keep}))
    path.chmod(0o600)
    return path


@pytest.mark.parametrize("keep", [145, 337])
def test_extended_window_rotates_only_after_full_span(dj2_repository, keep):
    lab = dj2_repository
    path = _policy(lab, keep)
    rows = [lab.publish() for _ in range(keep)]
    assert rows[-1]["keep"] == rows[-1]["count"] == keep
    assert "forget" not in lab.calls
    assert "prune" not in lab.calls
    assert lab.generation == [r["id"] for r in rows]
    path.unlink()
    next_row = lab.publish()
    assert next_row["keep"] == next_row["count"] == keep
    assert lab.generation == [*(r["id"] for r in rows[1:]), next_row["id"]]
    assert lab.calls.count("forget") == 1
    assert lab.calls.count("restore") == keep + 1
    assert lab.calls.count("check") == 1 + (keep + 1) // dj.CHECK_INTERVAL


def test_increase_legacy_limit_after_prior_rotation(dj2_repository):
    lab = dj2_repository
    ids = [lab.publish()["id"] for _ in range(19)]
    ledger = lab.folder / "ledger.json"
    legacy = json.loads(ledger.read_bytes())
    del legacy["keep"], legacy["evicted"]
    ledger.write_text(json.dumps(legacy))
    assert dj.initialize(lab.folder)["kept"] == ids[-13:]
    _policy(lab, 145)
    state = dj.initialize(lab.folder)
    assert state["keep"] == 145 and state["evicted"] == 6
    assert state["kept"] == ids[-13:]
    assert lab.publish()["count"] == 14
    path = _policy(lab, 13)
    row = lab.publish()
    assert row["keep"] == 145 and row["count"] == 15
    path.unlink()
    row = lab.publish()
    assert row["keep"] == 145 and row["count"] == 16
    assert lab.generation[:13] == ids[-13:]
    _policy(lab, 673)
    assert lab.publish()["keep"] == 673
    assert lab.calls.count("forget") == 6
    assert dj.initialize(lab.folder)["kept"] == list(lab.snapshots)
    assert dj.restore(lab.folder, ids[-13], lab.root / "manual")["id"] == ids[-13]


@pytest.mark.parametrize(
    "value",
    [
        b'{"schema": 1,"keep":12}',
        b'{"schema": 1,"keep":674}',
        b'{"schema": 1,"keep":true}',
        b'{"schema": true,"keep":145}',
        b'{"schema": 1,"keep":145.0}',
        b'{"schema": 1,"keep":"145"}',
        b'{"schema":1,"keep":145,"keep":13}',
        b'{"schema":1,"keep":145,"allow_shrink":true}',
        b'{"schema":1,"keep":145,"adaptive":false}',
        b'{"schema":1,"keep":145,"adaptive":1}',
        b'{"schema":1,"keep":145}' + b" " * 512,
        b"",
    ],
)
def test_bad_policy_blocks_publication_but_not_restore(dj2_repository, value):
    lab = dj2_repository
    path = _policy(lab, 145)
    sid = lab.publish()["id"]
    path.write_bytes(value)
    with pytest.raises(ValueError):
        lab.publish()
    assert lab.calls.count("backup") == 1
    assert "forget" not in lab.calls
    assert dj.restore(lab.folder, sid, lab.root / "manual")["count"] == 1


@pytest.mark.parametrize("kind", ["permissions", "symlink", "hardlink", "dangling"])
def test_policy_must_be_owner_only_and_unlinked(dj2_repository, kind):
    lab = dj2_repository
    path = _policy(lab, 145)
    if kind == "permissions":
        path.chmod(0o640)
    elif kind == "hardlink":
        (lab.root / "alias").hardlink_to(path)
    else:
        path.rename(lab.root / "symlink")
        path.symlink_to(lab.root / kind)
    with pytest.raises(ValueError):
        lab.publish()
    assert "backup" not in lab.calls


@pytest.mark.parametrize(
    "field,value", [("keep", 674), ("evicted", 1), ("evicted", -1), ("keep", False)]
)
def test_mutated_retention_receipt_cannot_authorize_rotation(
    dj2_repository, field, value
):
    lab = dj2_repository
    lab.publish()
    path = lab.folder / "ledger.json"
    record = json.loads(path.read_bytes())
    record[field] = value
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="ledger"):
        lab.publish()
    assert lab.calls.count("backup") == 1


def _adaptive(lab):
    path = lab.folder / "retention.json"
    path.write_text('{"schema":1,"keep":337,"adaptive":true}')
    path.chmod(0o600)
    return path


def test_adaptive_restores_history_as_space_returns(dj2_repository, monkeypatch):
    lab = dj2_repository
    path = _adaptive(lab)
    monkeypatch.setattr(dj, "_repo_bytes", lambda folder: 8 * dj.GIB)
    lab.free = 56 * dj.GIB
    ids = [lab.publish()["id"] for _ in range(32)]
    assert dj.initialize(lab.folder)["adaptive"] is True
    path.unlink()
    lab.free -= 12 * dj.GIB
    lab.calls.clear()
    point = lab.publish()
    assert point["keep"] == 337
    assert point["capacity"] == {
        "budget_bytes": 6 * dj.GIB,
        "repository_bytes": 8 * dj.GIB,
        "free_bytes": 44 * dj.GIB,
    }
    assert lab.generation == [*ids[4:], point["id"]]
    relevant = {"restore", "check", "forget", "prune"}
    assert [op for op in lab.calls if op in relevant] == [
        "restore",
        "check",
        "forget",
        "prune",
        "check",
    ]
    lab.free = 90 * dj.GIB
    next_row = lab.publish()
    assert next_row["capacity"]["budget_bytes"] == 16 * dj.GIB
    assert lab.generation == [*ids[4:], point["id"], next_row["id"]]
    _policy(lab, 13)
    current = dj.initialize(lab.folder)
    assert current["keep"] == 337 and current["adaptive"] is True
    assert current["evicted"] == 4


def test_floor_during_sustained_pressure_and_independent_restore(
    dj2_repository, monkeypatch
):
    lab = dj2_repository
    _adaptive(lab)
    ids = [lab.publish()["id"] for _ in range(32)]
    monkeypatch.setattr(dj, "_repo_bytes", lambda folder: 17 * dj.GIB)
    for _ in range(42):
        row = lab.publish()
        ids.append(row["id"])
        assert row["count"] >= 13
        assert lab.generation == ids[-row["count"] :]
        assert row["capacity"]["repository_bytes"] > row["capacity"]["budget_bytes"]
    assert row["count"] == 13
    assert dj.restore(lab.folder, ids[-13], lab.root / "manual")["id"] == ids[-13]
    assert dj.initialize(lab.folder)["evicted"] == len(ids) - 13


def test_growth_of_world_raises_adaptive_reserve(dj2_repository, monkeypatch):
    lab = dj2_repository
    monkeypatch.setattr(dj, "_repo_bytes", lambda folder: 10 * dj.GIB)
    lab.free = 60 * dj.GIB
    assert dj._capacity(lab.folder, 2 * dj.GIB)["budget_bytes"] == 15 * dj.GIB
    assert dj._capacity(lab.folder, 12 * dj.GIB)["budget_bytes"] == 8 * dj.GIB
    assert dj._capacity(lab.folder, 16 * dj.GIB)["budget_bytes"] == 2 * dj.GIB
    lab.free = 36 * dj.GIB
    assert dj._capacity(lab.folder, 16 * dj.GIB)["budget_bytes"] == 0


@pytest.mark.parametrize("failure", ["check", "restore", "reserve", "repack"])
def test_pressure_never_trades_history_for_failed_or_unsafe_rotation(
    dj2_repository, monkeypatch, failure
):
    lab = dj2_repository
    _adaptive(lab)
    ids = [lab.publish()["id"] for _ in range(20)]
    lab.calls.clear()
    lab.free = (32 if failure == "reserve" else 36) * dj.GIB
    monkeypatch.setattr(
        dj, "_repo_bytes", lambda folder: (21 if failure == "repack" else 5) * dj.GIB
    )
    lab.fail = failure
    with pytest.raises((OffsiteError, OSError)):
        lab.publish()
    assert "forget" not in lab.calls and "prune" not in lab.calls
    assert ("backup" in lab.calls) is (failure != "reserve")
    assert lab.generation == ids == dj.initialize(lab.folder)["kept"]
    lab.free = 80 * dj.GIB
    lab.fail = None
    monkeypatch.setattr(dj, "_repo_bytes", lambda folder: 5 * dj.GIB)
    next_row = lab.publish()
    assert lab.generation == [*ids, next_row["id"]]


def test_interrupted_prune_does_not_lose_maintenance_when_pressure_lifts(
    dj2_repository, monkeypatch
):
    lab = dj2_repository
    _adaptive(lab)
    monkeypatch.setattr(dj, "_repo_bytes", lambda folder: 6 * dj.GIB)
    ids = [lab.publish()["id"] for _ in range(20)]
    lab.free = 39 * dj.GIB
    lab.fail = "prune"
    with pytest.raises(OffsiteError):
        lab.publish()
    assert dj.initialize(lab.folder)["needs_check"]
    assert lab.generation == ids
    lab.free = 80 * dj.GIB
    lab.fail = None
    lab.calls.clear()
    lab.publish()
    assert (
        lab.calls.index("check") < lab.calls.index("backup") < lab.calls.index("prune")
    )
    assert lab.calls.count("check") == 2
    assert not dj.initialize(lab.folder)["needs_check"]
    assert lab.generation == list(lab.snapshots)


@pytest.mark.parametrize("keep", [49, 145])
def test_explicit_correction_before_window_fills_preserves_every_id(
    dj2_repository, keep
):
    lab = dj2_repository
    path = _adaptive(lab)
    ids = [lab.publish()["id"] for _ in range(13)]
    path.write_text(json.dumps({"schema": 1, "keep": keep, "adaptive": True}))
    assert dj.initialize(lab.folder)["keep"] == 337
    dj.confirm_initial_limit(lab.folder, previous=337, requested=keep)
    data = dj.initialize(lab.folder)
    assert data["keep"] == keep and data["adaptive"]
    assert data["kept"] == lab.generation == list(lab.snapshots) == ids
    assert "forget" not in lab.calls and "prune" not in lab.calls
    with pytest.raises(ValueError, match="initial"):
        dj.confirm_initial_limit(lab.folder, previous=337, requested=keep)
    for _ in range(keep - len(ids)):
        ids.append(lab.publish()["id"])
    assert lab.generation == ids
    assert lab.publish()["count"] == keep
    assert lab.generation[:-1] == ids[1:]


@pytest.mark.parametrize(
    "reason", ["missing", "mismatch", "pending", "mature", "fixed"]
)
def test_initial_correction_requires_matching_clean_repo(dj2_repository, reason):
    lab = dj2_repository
    path = _adaptive(lab)
    for _ in range(14 if reason == "mature" else 1):
        lab.publish()
    if reason == "pending":
        lab.fail = "partial"
        with pytest.raises(OffsiteError):
            lab.publish()
    path.write_text('{"schema":1,"keep":49,"adaptive":true}')
    if reason == "fixed":
        _policy(lab, 49)
    if reason == "missing":
        path.unlink()
    with pytest.raises(ValueError, match="initial"):
        dj.confirm_initial_limit(
            lab.folder, previous=337, requested=48 if reason == "mismatch" else 49
        )
    assert dj.initialize(lab.folder)["keep"] == 337
    assert "forget" not in lab.calls


def test_profile_switch_refused_even_before_first_snapshot(dj2_repository):
    lab = dj2_repository
    assert dj.initialize(lab.folder, profile="horizon")["profile"] == "horizon"
    for other in ("cte2", "dj2", "pumpkin", "other"):
        with pytest.raises(ValueError):
            dj.initialize(lab.folder, profile=other)
    assert "backup" not in lab.calls and "forget" not in lab.calls


@pytest.mark.parametrize(
    "names", [(), ("homes.json",), ("claims.json",), ("homes.json", "claims.json")]
)
def test_pumpkin_verified_world_and_optional_plugin_state(dj2_repository, names):
    lab = dj2_repository
    files = pumpkin_files(lab, names)
    row = dj.publish(lab.folder, lab.source, files, profile="pumpkin")
    sid = row["id"]
    assert row["mirror_ready"] and lab.generation == [sid]
    target = lab.root / "manual"
    dj.restore(lab.folder, sid, target, profile="pumpkin")
    assert (target / "world/level.dat").read_bytes() == lab.actual
    for name in names:
        assert (target / UTILITIES / name).read_bytes() == name.encode()
    if names:
        lab.images[sid][f"{UTILITIES}/{names[0]}"] = b"changed"
        with pytest.raises(ValueError, match="differs"):
            dj.restore(lab.folder, sid, lab.root / "changed", profile="pumpkin")
        assert not (lab.root / "changed").exists()


@pytest.mark.parametrize("profile", ["cte2", "horizon"])
def test_plugin_state_is_exclusive_to_pumpkin(dj2_repository, profile):
    lab = dj2_repository
    files = pumpkin_files(lab, ["homes.json"])
    with pytest.raises(ValueError):
        dj.publish(lab.folder, lab.source, files, profile=profile)
    assert not lab.calls


@pytest.mark.parametrize("case", ["unlisted", "unexpected", "symlink", "oversize"])
def test_pumpkin_rejects_unexpected_or_linked_state_before_backup(dj2_repository, case):
    lab = dj2_repository
    files = pumpkin_files(lab, ["claims.json"])
    data = lab.source / UTILITIES
    if case == "unlisted":
        del files[f"{UTILITIES}/claims.json"]
    if case == "unexpected":
        (data / "token.json").write_bytes(b"other")
    if case == "symlink":
        data.rename(lab.root / "linked")
        data.symlink_to(lab.root / "linked")
    if case == "oversize":
        with (data / "claims.json").open("wb") as stream:
            stream.truncate(16 * 1024**2 + 1)
    with pytest.raises(ValueError):
        dj.publish(lab.folder, lab.source, files, profile="pumpkin")
    assert not lab.calls


def test_pumpkin_refuses_foreign_snapshot_roots(dj2_repository):
    lab = dj2_repository
    files = pumpkin_files(lab, ["homes.json"])
    sid = dj.publish(lab.folder, lab.source, files, profile="pumpkin")["id"]
    lab.snapshots[sid]["paths"][0] = str(lab.root / "other/plugins")
    with pytest.raises(ValueError, match="Unexpected snapshot"):
        dj.publish(lab.folder, lab.source, files, profile="pumpkin")
    assert lab.calls.count("backup") == 1 and "forget" not in lab.calls

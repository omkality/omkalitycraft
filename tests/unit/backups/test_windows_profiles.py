"""Check the legacy DJ2 job and opt-in multi-world Windows download."""

import json
import os
import sys
import threading
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deploy.offsite import pull_hourly_windows as client
from tests.fixtures.unit.backups.dj2_mirror import mirror

__all__ = ["mirror"]


def _args(lab):
    return SimpleNamespace(
        destination=lab.args.destination,
        state=lab.args.destination.parent / "old.json",
        ssh="ssh.exe",
        ssh_config="ssh.conf",
        all_profiles=True,
    )


def _dispatch(lab, monkeypatch, blocked, replies=None):
    # The fixture has one simulated VPS repository; serialize reads and receipts
    # only there. Local downloads, state files and locks are independent.
    requests = defaultdict(list)
    guard = threading.Lock()

    def remote(args, request, **kwargs):
        server = getattr(args, "profile", "dj2")
        with guard:
            requests[server].append(request)
            if (server, request) in blocked:
                raise OSError("Temporary interruption")
            if replies is not None and (server, request) in replies:
                return replies[server, request]
            return lab.remote(args, request, **kwargs)

    monkeypatch.setattr(client, "_remote", remote)
    return requests


def _load(path):
    return json.loads(path.read_bytes())


@pytest.mark.parametrize("profile", ["dj2", "cte2", "horizon", "pumpkin"])
def test_profile_wire_format(monkeypatch, profile):
    run = Mock(return_value=SimpleNamespace(stdout=b"OK"))
    monkeypatch.setattr(client.subprocess, "run", run)
    args = SimpleNamespace(ssh="ssh.exe", ssh_config="ssh.conf", profile=profile)
    for command in ("list", "restic-get " + "a" * 64 + " " + "b" * 64):
        assert client._remote(args, command) == b"OK"
        argv = run.call_args.args[0]
        prefix = "" if profile == "dj2" else f"profile {profile} "
        assert argv[-2:] == ["omk-hourly-backup", prefix + command]
        assert len(argv[-1]) <= 190
    args.profile = "../other"
    with pytest.raises(ValueError):
        client._remote(args, "list")
    assert run.call_count == 2


def test_unmodified_task_then_installer_marker_and_resume(mirror, monkeypatch):
    args = _args(mirror)
    argv = ["pull_hourly_windows.pyw"]
    for key in ("destination", "state", "ssh", "ssh_config"):
        argv.extend(["--" + key.replace("_", "-"), str(getattr(args, key))])
    monkeypatch.setattr(sys, "argv", argv)
    program = args.state.parent / argv[0]
    monkeypatch.setattr(client, "__file__", str(program))
    blocked = set()
    commands = _dispatch(mirror, monkeypatch, blocked)
    assert client.main() == 0
    assert set(commands) == {"dj2"}
    old_state = _load(args.state)
    assert old_state["ok"] and old_state["received"] == [mirror.archive["snapshot"]]
    old = args.destination / mirror.archive["snapshot"] / "archive.zip"
    stamp = old.stat().st_mtime_ns
    commands.clear()
    marker = Path(str(program) + ".all-profiles")
    marker.write_bytes(b"OmkalityCraft Windows receiver v1: dj2 cte2 horizon\n")
    blocked.update({("cte2", "restic-head"), ("horizon", "list")})
    assert client.main() == 1
    assert commands["dj2"] == ["restic-head", "list"]
    cte = _load(args.destination / "cte2/state.json")
    hor = _load(args.destination / "horizon/state.json")
    assert cte["zip_ok"] and not cte["restic"]["ok"]
    assert hor["restic"]["ok"] and not hor["zip_ok"]
    assert not cte["ok"] and not hor["ok"] and _load(args.state)["ok"]
    commands.clear()
    blocked.clear()
    assert client.main() == 0
    assert not any(cmd.startswith("get ") for cmd in commands["cte2"])
    assert not any(cmd.startswith("restic-get ") for cmd in commands["horizon"])
    assert old.stat().st_mtime_ns == stamp
    for name in ("cte2", "horizon"):
        folder = args.destination / name
        assert _load(folder / "state.json")["ok"]
        assert (
            folder / mirror.archive["snapshot"] / "archive.zip"
        ).read_bytes() == old.read_bytes()
        assert (folder / "restic/CURRENT").read_text().strip() == mirror.generation
    commands.clear()
    assert client.main() == 0
    assert commands == {k: ["restic-head", "list"] for k in ("dj2", "cte2", "horizon")}
    commands.clear()
    marker.write_bytes(b"OmkalityCraft Windows receiver v2: dj2 cte2 horizon pumpkin\n")
    assert client.main() == 0
    assert set(commands) == {"dj2", "cte2", "horizon", "pumpkin"}
    assert _load(args.destination / "pumpkin/state.json")["ok"]
    assert old.stat().st_mtime_ns == stamp
    commands.clear()
    marker.write_bytes(client.ALL_PROFILES.rstrip(b"\n"))
    with pytest.raises(ValueError, match="marker"):
        client.main()
    assert not commands


def test_preexisting_unmanaged_path_never_adopted(mirror, monkeypatch):
    args = _args(mirror)
    root = args.destination / "cte2"
    root.mkdir(parents=True)
    (root / "state.json").write_bytes(b"untouched")
    unexpected = root / ("snapshot-" + "0" * 32)
    unexpected.mkdir()
    (unexpected / "archive.zip").write_bytes(b"other archive")
    requests = _dispatch(mirror, monkeypatch, set())
    assert not client._run(args)
    assert set(requests) == {"dj2", "horizon", "pumpkin"}
    assert (root / "state.json").read_bytes() == b"untouched"
    assert (unexpected / "archive.zip").read_bytes() == b"other archive"
    assert not (root / ".omk-receiver").exists()
    assert (
        _load(args.state)["ok"] and _load(args.destination / "horizon/state.json")["ok"]
    )


@pytest.mark.parametrize("profile", ["cte2", "horizon", "pumpkin"])
def test_missing_first_zip_is_not_acknowledged(mirror, monkeypatch, profile):
    args = _args(mirror)
    local = client._profile_args(args, profile)
    monkeypatch.setattr(client, "_remote", lambda *_: b"[]")
    with pytest.raises(ValueError, match="ZIP"):
        client.sync(local, [])
    assert client.sync(args, []) == []


def test_first_pumpkin_wait_then_zip_then_first_snapshot(mirror, monkeypatch):
    args = _args(mirror)
    folder = args.destination / "pumpkin"
    replies = {("pumpkin", "restic-head"): b"pending\n", ("pumpkin", "list"): b"[]"}
    requests = _dispatch(mirror, monkeypatch, set(), replies)
    assert client._run(args)
    assert set(requests) == {"dj2", "cte2", "horizon", "pumpkin"}
    assert requests["pumpkin"] == ["restic-head", "list"]
    state = _load(folder / "state.json")
    assert state["pending"] and not state["ok"] and not state["zip_ok"]
    assert state["restic"] == {"ok": False, "pending": True}
    assert state["received"] == [] and not (folder / "restic/CURRENT").exists()
    for path in (
        args.state,
        *(args.destination / p / "state.json" for p in ("cte2", "horizon")),
    ):
        assert _load(path)["ok"]

    replies.pop(("pumpkin", "list"))
    requests.clear()
    assert client._run(args)
    state = _load(folder / "state.json")
    assert state["pending"] and state["zip_ok"] and not state["ok"]
    assert state["received"] == [mirror.archive["snapshot"]]
    archive = folder / mirror.archive["snapshot"] / "archive.zip"
    assert archive.read_bytes() == b"daily synthetic ZIP"
    assert not any(cmd.startswith("restic-complete ") for cmd in requests["pumpkin"])
    requests.clear()
    replies.clear()
    assert client._run(args)
    state = _load(folder / "state.json")
    assert state["ok"] and state["zip_ok"] and "pending" not in state
    assert state["restic"] == {"ok": True, "generation": mirror.generation}
    assert "restic-complete " + mirror.generation in requests["pumpkin"]
    assert not any(cmd.startswith("get ") for cmd in requests["pumpkin"])


@pytest.mark.parametrize(
    ("profile", "reply"),
    [
        ("dj2", b"pending\n"),
        ("cte2", b"pending\n"),
        ("horizon", b"pending\n"),
        ("pumpkin", b"pending"),
        ("pumpkin", b"pending\r\n"),
        ("pumpkin", b"pending\n\n"),
    ],
)
def test_wait_requires_exact_reply_and_profile(mirror, monkeypatch, profile, reply):
    args = _args(mirror)
    requests = _dispatch(mirror, monkeypatch, set(), {(profile, "restic-head"): reply})
    assert not client._run_profile(args, profile)
    state = _load(client._profile_args(args, profile).state)
    assert not state["ok"] and "pending" not in state and state["zip_ok"]
    assert state["restic"] == {"ok": False, "error": "ValueError"}
    assert not any(cmd.startswith("restic-complete ") for cmd in requests[profile])


def test_pumpkin_wait_does_not_hide_unavailable_zip(mirror, monkeypatch):
    args = _args(mirror)
    replies = {("pumpkin", "restic-head"): b"pending\n"}
    blocked = {("pumpkin", "list")}
    _dispatch(mirror, monkeypatch, blocked, replies)
    assert not client._run_profile(args, "pumpkin")
    blocked.clear()
    assert client._run_profile(args, "pumpkin")
    replies["pumpkin", "list"] = b"[]"
    assert not client._run_profile(args, "pumpkin")
    state = _load(args.destination / "pumpkin/state.json")
    assert not state["ok"] and not state["zip_ok"] and "pending" not in state
    assert state["received"] == [mirror.archive["snapshot"]]


def test_pumpkin_wait_during_transfer_never_switches_current(mirror, monkeypatch):
    args = _args(mirror)
    folder = args.destination / "pumpkin"

    def rotate(local, request, **kwargs):
        if request == "restic-head" and "restic-head" in mirror.commands:
            return b"pending\n"
        return mirror.remote(local, request, **kwargs)

    monkeypatch.setattr(client, "_remote", rotate)
    for _ in range(2):
        assert not client._run_profile(args, "pumpkin")
        status = _load(folder / "state.json")
        assert status["zip_ok"] and "pending" not in status and not status["ok"]
        assert not (folder / "restic/CURRENT").exists()
        assert not (mirror.folder / "mirror-received.json").exists()
    monkeypatch.setattr(client, "_remote", mirror.remote)
    assert client._run_profile(args, "pumpkin")
    assert (folder / "restic/CURRENT").read_text().strip() == mirror.generation


@pytest.mark.parametrize("loss", ["remote", "local", "state"])
def test_missing_pumpkin_snapshot_cannot_return_to_waiting(mirror, monkeypatch, loss):
    args = _args(mirror)
    folder = args.destination / "pumpkin"
    replies = {}
    requests = _dispatch(mirror, monkeypatch, set(), replies)
    assert client._run_profile(args, "pumpkin")
    if loss == "local":
        (folder / "restic").rename(folder / "disconnected")
    elif loss == "state":
        (folder / "state.json").unlink()
    replies["pumpkin", "restic-head"] = b"pending\n"
    requests.clear()
    for _ in range(2):
        assert not client._run_profile(args, "pumpkin")
        state = _load(folder / "state.json")
        assert not state["restic"]["ok"] and "pending" not in state
        assert state["zip_ok"] and state["received"] == [mirror.archive["snapshot"]]
        if loss != "state":
            assert state["restic"]["last_generation"] == mirror.generation
        if loss != "local":
            assert (folder / "restic/CURRENT").read_text().strip() == mirror.generation
    assert not any(cmd.startswith("restic-complete ") for cmd in requests["pumpkin"])


@pytest.mark.parametrize("name", ["cte2", "pumpkin"])
def test_mixed_state_or_changed_owner_is_rejected(mirror, monkeypatch, name):
    args = _args(mirror)
    requests = _dispatch(mirror, monkeypatch, set())
    args.state = args.destination / name / "state.json"
    with pytest.raises(ValueError, match="overlap"):
        client._run(args)
    args = _args(mirror)
    profile = client._profile_args(args, name)
    (profile.destination / ".omk-receiver").write_bytes(b"not managed")
    assert not client._run_profile(args, name)
    assert not requests


@pytest.mark.skipif(os.name == "nt", reason="symbolic link creation is not guaranteed")
def test_linked_path_rejected_before_profile_write(mirror, monkeypatch):
    args = _args(mirror)
    requests = _dispatch(mirror, monkeypatch, set())
    args.destination.mkdir()
    target = args.destination.parent / "other"
    target.mkdir()
    (args.destination / "horizon").symlink_to(target, target_is_directory=True)
    assert not client._run_profile(args, "horizon")
    assert not requests and not list(target.iterdir())

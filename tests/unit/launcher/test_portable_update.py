"""Portable entry point promotion on the existing health handoff protocol."""

import json
import os
from unittest.mock import patch

import pytest

from launcher.update import portable
from tests.fixtures.unit.launcher.launcher_updates import portable_upgrade, updates

__all__ = ["portable_upgrade", "updates"]


def test_promote_after_health_from_reverified_zip(portable_upgrade):
    case = portable_upgrade
    case.update.entrypoint.write_bytes(b"bad application")
    case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"new application"
    assert (
        case.new / "launcher/assets/deployment.json"
    ).read_bytes() == b"new settings"
    assert (
        json.loads((case.root / "release-info.json").read_bytes())["version"] == "1.2"
    )
    assert not case.old.exists() and not case.zip.exists()
    assert case.update.folder.is_dir()
    for name in ("userdata/profile", "instances/cte2/options.txt", "unrelated"):
        assert (case.root / name).read_bytes() == case.files[name]


@pytest.mark.parametrize(
    "reason",
    [
        "archive",
        "metadata",
        "higher",
        "busy",
        "conflict",
        "foreign",
        "info",
        "activation",
    ],
)
def test_failed_promotion_never_breaks_existing_entry_point(
    portable_upgrade, monkeypatch, reason
):
    case = portable_upgrade
    state = case.child._state()
    if reason == "archive":
        case.zip.write_bytes(b"bad zip")
    elif reason == "metadata":
        (case.child.cache / "metadata/targets.json").write_bytes(b"{}")
    elif reason == "higher":
        state["highest_version"] = "2.0"
        case.child.state_file.write_text(json.dumps(state))
    elif reason == "busy":
        monkeypatch.setattr(
            portable.psutil, "wait_procs", lambda procs, timeout: ([], procs)
        )
    elif reason == "conflict":
        case.new.mkdir()
        (case.new / "owner.txt").write_bytes(b"keep")
    elif reason == "foreign":
        monkeypatch.setattr(
            portable.sys, "executable", str(case.update.folder / "not-the-launcher")
        )
    elif reason == "info":
        (case.root / "release-info.json").write_text(
            '{"platform":"other","version":"0.1"}'
        )
    elif reason == "activation":
        state["failed"] = [case.update.digest]
        case.child.state_file.write_text(json.dumps(state))
        monkeypatch.setattr("launcher.updater.time.sleep", lambda _: None)
    case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"old application"
    assert (
        case.old / "launcher/assets/deployment.json"
    ).read_bytes() == b"old settings"
    assert case.zip.exists()
    assert (case.root / "userdata/profile").read_bytes() == b"private"
    if reason == "conflict":
        assert (case.new / "owner.txt").read_bytes() == b"keep"


def test_retries_locked_entry_point_without_downloading_again(
    portable_upgrade, monkeypatch
):
    case = portable_upgrade
    replace = os.replace

    def locked(source, dest):
        if dest == case.executable:
            raise PermissionError
        return replace(source, dest)

    monkeypatch.setattr(portable.time, "sleep", lambda _: None)
    with patch.object(portable.os, "replace", side_effect=locked):
        case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"old application"
    assert case.zip.exists() and case.old.is_dir() and case.new.is_dir()
    case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"new application"
    assert not case.zip.exists() and not case.old.exists()


def test_exited_but_unreaped_parent_does_not_block_update(
    portable_upgrade, monkeypatch
):
    case = portable_upgrade
    case.parents[0].status.return_value = portable.psutil.STATUS_ZOMBIE
    monkeypatch.setattr(
        portable.psutil, "wait_procs", lambda procs, timeout: ([], procs)
    )
    case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"new application"
    assert not case.zip.exists()


def test_linked_runtime_is_not_followed(portable_upgrade):
    case = portable_upgrade
    try:
        case.new.symlink_to(case.old, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlinks unavailable")
    case.child.cleanup_after_start(case.parents)
    assert case.executable.read_bytes() == b"old application"
    assert (
        case.old / "launcher/assets/deployment.json"
    ).read_bytes() == b"old settings"

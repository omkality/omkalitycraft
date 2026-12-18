"""Exercise the local Mac checks and the Windows and Linux workflow matrix."""

import json
from unittest.mock import Mock

import pytest
import yaml

from scripts.release import check_macos as mac
from tests.fixtures.unit.release.macos_check import (
    mac_build_fixture,  # noqa: F401
    mac_candidate_fixture,  # noqa: F401
)


def test_macos_runner_is_reserved_for_real_launcher_candidates():
    root = mac.PROJECT_ROOT / ".github/workflows"
    workflow = yaml.load((root / "checks.yml").read_bytes(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {
        "push",
        "pull_request",
        "workflow_dispatch",
        "workflow_call",
    }
    assert not workflow["on"]["workflow_dispatch"]
    for name in ("owner_tui", "desktop", "portable"):
        assert workflow["jobs"][name]["strategy"]["matrix"]["os"] == [
            "windows-2025",
            "ubuntu-24.04",
        ]
    for path in root.glob("*.yml"):
        if path.name == "launcher.yml":
            continue
        for job in yaml.load(path.read_bytes(), Loader=yaml.BaseLoader)[
            "jobs"
        ].values():
            assert "macos" not in str(job.get("runs-on", "")).lower()
            assert "macos" not in str(job.get("strategy", {})).lower()
    assert not (root / "retry-macos-startup.yml").exists()


def test_local_checks_keep_native_tests_sequential(monkeypatch):
    run = Mock()
    monkeypatch.setattr(mac.subprocess, "run", run)
    monkeypatch.setenv("OMK_TEST_QT_GC_STRESS", "1")
    mac._native_tests()
    tui, unit, desktop, stress = run.call_args_list
    assert tui.args[0][-1] == "scripts/check_owner_tui.py"
    assert unit.args[0][-3:] == ["-n", "4", "--dist=loadfile"]
    for call in (desktop, stress):
        assert call.args[0][-2:] == ["-n", "0"]
        assert call.kwargs["env"]["QT_QPA_PLATFORM"] == "offscreen"
    assert "OMK_TEST_QT_GC_STRESS" not in desktop.kwargs["env"]
    assert stress.kwargs["env"]["OMK_TEST_QT_GC_STRESS"] == "1"
    assert stress.args[0].count("tests/ui") == 3


def test_loopback_uses_fresh_keys_and_records_exact_archive(tmp_path, mac_build):
    path = mac.check_macos(tmp_path / "local")
    record = json.loads(path.read_bytes())
    assert record["kind"] == "loopback"
    assert record["commit"] == "b" * 40
    assert record["manual_game_checks"] == "pending"
    assert record["sha256"] == mac.sha256_file(mac_build.build.return_value)
    fixture = mac_build.prepare.call_args.args[0]
    assert not fixture.exists()
    assert (
        mac_build.build.call_args.args[1] == fixture / "repository/metadata/1.root.json"
    )
    assert mac_build.build.call_args.args[2:4] == ("http://127.0.0.1:9",) * 2
    mac_build.smoke_finder.assert_called_once_with(
        mac_build.build.return_value, mac.VERSION
    )
    mac_build.smoke_archive.assert_called_once_with(
        mac_build.build.return_value, version=mac.VERSION, fixture=fixture
    )
    mac_build.smoke_upgrade.assert_called_once_with(
        mac_build.build.return_value, mac.VERSION, fixture
    )
    with pytest.raises(FileExistsError):
        mac.check_macos(tmp_path / "local")


@pytest.mark.parametrize("horizon", [False, True])
def test_mac_candidate_checks_pinned_root_and_profile_generation(
    tmp_path, mac_build, mac_candidate, horizon
):
    if horizon:
        mac_candidate["minimum_pack_generations"]["horizon"] = 2
    report = mac.check_macos(tmp_path / "candidate", mac_candidate)
    record = json.loads(report.read_bytes())
    assert record["kind"] == "candidate"
    assert record["tuf_root_sha256"] == mac_candidate["tuf_root_sha256"]
    assert (
        record["minimum_pack_generations"] == mac_candidate["minimum_pack_generations"]
    )
    args = mac_build.build.call_args
    assert args.args[2:4] == (mac_candidate["origin"],) * 2
    assert args.kwargs["include_horizon"] is horizon
    assert args.kwargs["include_pumpkin"] and args.kwargs["send_client_reports"]
    assert args.kwargs["download_mirrors"] == mac_candidate["download_mirrors"]
    mac_build.smoke_upgrade.assert_not_called()


@pytest.mark.parametrize(
    "failure", ["platform", "dirty", "root", "archive", "handoff", "revision"]
)
def test_failed_checks_leave_no_success_record(
    tmp_path, mac_build, mac_candidate, failure
):
    if failure == "platform":
        mac_build.current_platform.return_value = "linux-x64"
    if failure == "dirty":
        mac_build._revision.return_value = ("b" * 40, True)
    if failure == "root":
        mac_candidate["tuf_root_sha256"] = "0" * 64
    if failure == "archive":
        mac_build.smoke_archive.side_effect = lambda *args, **kwargs: args[
            0
        ].write_bytes(b"changed")
    if failure == "handoff":
        mac_build.smoke_archive.side_effect = RuntimeError("handoff")
    if failure == "revision":
        mac_build._revision.side_effect = [("b" * 40, False), ("d" * 40, False)]
    with pytest.raises((RuntimeError, ValueError)):
        mac.check_macos(tmp_path / "failed", mac_candidate)
    assert not (tmp_path / "failed/verification.json").exists()
    if failure in ("root", "platform", "dirty"):
        mac_build.build.assert_not_called()

import sys
from unittest.mock import Mock

import pytest

from scripts.release import record_deployment
from scripts.release.record_deployment import Deployment, GitHub, record, verify_vps


def test_wrong_vps_digest_prevents_a_deployment_record(tmp_path):
    api = Mock(spec=GitHub)
    proof = tmp_path / "verified-sha256.txt"
    proof.write_text("2" * 64 + "  deployed.hmod\n", encoding="utf-8")

    with pytest.raises(ValueError, match="SHA-256"):
        verify_vps(api, "a" * 40, "horizon", "0.1.0", "1" * 64, proof)

    api.request.assert_not_called()


@pytest.mark.parametrize(
    "component", ["profile-backups", "hourly-backups", "dj2-backup", "recovery-console"]
)
def test_backup_components_reject_even_a_matching_single_digest(tmp_path, component):
    api = Mock(spec=GitHub)
    proof = tmp_path / "verified-sha256.txt"
    proof.write_text("1" * 64 + "  backup.py\n", encoding="utf-8")

    with pytest.raises(ValueError, match="backups"):
        verify_vps(api, "a" * 40, component, "0.1.0", "1" * 64, proof)

    api.request.assert_not_called()


def test_other_vps_components_still_accept_their_installed_hash(tmp_path):
    api = Mock(spec=GitHub)
    api.request.return_value = {"sha": "a" * 40}
    proof = tmp_path / "verified-sha256.txt"
    proof.write_text("1" * 64 + "  deployed.hmod\n", encoding="utf-8")

    deployment = verify_vps(api, "a" * 40, "horizon", "0.1.0", "1" * 64, proof)

    assert deployment == Deployment(
        "vps-prod", "a" * 40, "horizon", "0.1.0", {"horizon": "1" * 64}
    )
    api.request.assert_called_once_with("GET", "commits/" + "a" * 40)


@pytest.mark.parametrize("failure", [None, "proof", "revision"])
def test_backups_command_requires_verified_profiles_and_commit(
    tmp_path, monkeypatch, failure
):
    commit = "0123456789abcdef" * 2 + "12345678"
    proof = tmp_path / "proof.json"
    digests = {"dj2": "1" * 64, "cte2": "2" * 64, "horizon": "3" * 64}
    verify = Mock(return_value=(commit, digests))
    if failure == "proof":
        verify.side_effect = ValueError("Incomplete backup proof")
    monkeypatch.setattr(record_deployment, "verify_proof", verify)
    api = Mock(spec=GitHub)
    api.request.return_value = {"sha": "b" * 40 if failure == "revision" else commit}
    publish = Mock(return_value=42)
    monkeypatch.setattr(record_deployment, "github_token", Mock(return_value="test"))
    monkeypatch.setattr(record_deployment, "GitHub", Mock(return_value=api))
    monkeypatch.setattr(record_deployment, "record", publish)
    monkeypatch.setattr(
        sys,
        "argv",
        ["record_deployment", "backups", "--revision", commit, "--proof", str(proof)],
    )

    if failure:
        with pytest.raises(SystemExit) as exc:
            record_deployment.main()
        assert exc.value.code == 1
        publish.assert_not_called()
    else:
        assert record_deployment.main() == 0
        publish.assert_called_once_with(
            api, Deployment("vps-prod", commit, "profile-backups", commit[:12], digests)
        )
    verify.assert_called_once_with(commit, proof)
    if failure == "proof":
        api.request.assert_not_called()
    else:
        api.request.assert_called_once_with("GET", f"commits/{commit}")


def test_completed_record_is_not_duplicated():
    api = Mock(spec=GitHub)
    rollout = Deployment(
        "vps-prod", "a" * 40, "horizon", "0.1.0", {"horizon": "1" * 64}
    )
    api.request.side_effect = [
        [{"id": 42, "payload": rollout.payload}],
        [{"state": "success"}],
    ]

    assert record(api, rollout) == 42

    assert [call.args[0] for call in api.request.call_args_list] == ["GET", "GET"]


def test_missing_status_is_added_to_existing_deployment():
    api = Mock(spec=GitHub)
    rollout = Deployment(
        "launcher-stable", "a" * 40, "launcher", "0.3.22", {"windows-x64": "1" * 64}
    )
    api.request.side_effect = [[{"id": 42, "payload": rollout.payload}], [], {}]

    assert record(api, rollout) == 42

    request = api.request.call_args.args
    assert request[:2] == ("POST", "deployments/42/statuses")
    assert request[2]["state"] == "success"

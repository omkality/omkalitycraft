from unittest.mock import Mock

import pytest

from scripts.release.record_deployment import Deployment, GitHub, record, verify_vps


def test_wrong_vps_digest_prevents_a_deployment_record(tmp_path):
    api = Mock(spec=GitHub)
    proof = tmp_path / "verified-sha256.txt"
    proof.write_text("2" * 64 + "  deployed.hmod\n", encoding="utf-8")

    with pytest.raises(ValueError, match="SHA-256"):
        verify_vps(api, "a" * 40, "horizon", "0.1.0", "1" * 64, proof)

    api.request.assert_not_called()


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

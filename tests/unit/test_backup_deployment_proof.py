import hashlib
import json
import subprocess
from unittest.mock import Mock

import pytest

from scripts.release import (
    check_backup_deployment as check,
    record_deployment as deploy,
)

SHA = "c" * 40
REFERENCE = "d" * 40
SLOT = 1_800_000_000


def _proof():
    return {
        "schema": 2,
        "after": SLOT - 1,
        "checked": SLOT + 1250,
        "profiles": {
            name: {
                "revision": SHA,
                "modules": {
                    key: hashlib.sha256(key.encode()).hexdigest()
                    for key in check.MODULES
                },
                "slot": SLOT + offset * 60,
                "completed": SLOT + offset * 60 + 10,
                "trigger": (SLOT + offset * 60) * 1_000_000 + 100_000,
                "start": (SLOT + offset * 60) * 1_000_000 + 120_000,
                "exit": (SLOT + offset * 60 + 10) * 1_000_000 + 250_000,
                "snapshot": str(i) * 64,
            }
            for i, (name, offset) in enumerate(check.PROFILES.items())
        },
    }


def _installed(tmp_path, monkeypatch, data, *, changed_in=None):
    def git(args, **kwargs):
        assert args[:4] == ["git", "--no-replace-objects", "cat-file", "blob"]
        rev, file = args[4].split(":")
        assert rev in {SHA, REFERENCE} and file.endswith(".py")
        if rev == changed_in and file == "omk/backups/dj2_mirror.py":
            return b"other mirror implementation"
        return file[:-3].replace("/", ".").encode()

    monkeypatch.setattr(check.time, "time", lambda: SLOT + 1251)
    monkeypatch.setattr(check.subprocess, "check_output", git)
    path = tmp_path / "proof.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_identical_code_reuses_deployment_for_installed_commit(tmp_path, monkeypatch):
    proof = _installed(tmp_path, monkeypatch, _proof())
    api = Mock(spec=deploy.GitHub)
    api.request.side_effect = lambda method, path: {
        "sha": path.removeprefix("commits/")
    }
    original = deploy.verify_backups(api, SHA, proof)
    api.request.reset_mock()
    compared = deploy.verify_backups(api, REFERENCE, proof)
    assert [c.args for c in api.request.call_args_list] == [
        ("GET", f"commits/{SHA}"),
        ("GET", f"commits/{REFERENCE}"),
    ]
    assert original == compared
    assert compared.revision == SHA and compared.version == SHA[:12]
    api.request.reset_mock()
    api.request.side_effect = [
        [{"id": 42, "payload": original.payload}],
        [{"state": "success"}],
    ]
    assert deploy.record(api, compared) == 42
    assert "sha=" + SHA in api.request.call_args_list[0].args[1]
    assert [call.args[0] for call in api.request.call_args_list] == ["GET", "GET"]


@pytest.mark.parametrize("unknown", [SHA, REFERENCE])
def test_unknown_commit_blocks_registration_even_with_matching_hashes(
    tmp_path, monkeypatch, unknown
):
    proof = _installed(tmp_path, monkeypatch, _proof())
    api = Mock(spec=deploy.GitHub)

    def lookup(method, path):
        assert method == "GET"
        rev = path.removeprefix("commits/")
        return {"sha": "0" * 40 if rev == unknown else rev}

    api.request.side_effect = lookup
    with pytest.raises(ValueError, match="SHA"):
        deploy.verify_backups(api, REFERENCE, proof)


@pytest.mark.parametrize(
    "changed_in,reason",
    [(SHA, "целостност"), (REFERENCE, "обновлен")],
)
def test_installed_integrity_and_freshness_are_independent(
    tmp_path, monkeypatch, changed_in, reason
):
    proof = _installed(tmp_path, monkeypatch, _proof(), changed_in=changed_in)
    api = Mock(spec=deploy.GitHub)
    with pytest.raises(ValueError, match=reason):
        deploy.verify_backups(api, REFERENCE, proof)
    api.request.assert_not_called()


def test_one_deployment_cannot_represent_mixed_installed_commits(tmp_path, monkeypatch):
    data = _proof()
    data["profiles"]["cte2"]["revision"] = REFERENCE
    proof = _installed(tmp_path, monkeypatch, data)
    with pytest.raises(ValueError, match="разные коммиты"):
        check.verify_proof(REFERENCE, proof)


def test_record_only_contains_code_digests(tmp_path, monkeypatch):
    data = _proof()
    path = _installed(tmp_path, monkeypatch, data)
    api = Mock(spec=deploy.GitHub)
    api.request.return_value = {"sha": SHA}
    item = deploy.verify_backups(api, SHA, path)
    assert item.task == "deploy:profile-backups"
    assert item.environment == "vps-prod"
    assert item.digests.keys() == {"dj2", "cte2", "horizon"}
    assert len(set(item.digests.values())) == 1
    assert all(len(value) == 64 for value in item.digests.values())
    for row in data["profiles"].values():
        row["snapshot"] = "f" * 64
    path.write_text(json.dumps(data), encoding="utf-8")
    assert deploy.verify_backups(api, SHA, path).payload == item.payload
    assert "snapshot" not in json.dumps(item.payload)


@pytest.mark.parametrize(
    "field,seconds",
    [
        ("trigger", -1800),
        ("start", -1800),
        ("exit", -1800),
        ("exit", -1),
        ("exit", 3600),
        ("start", 15),
    ],
)
def test_snapshot_must_come_from_the_scheduled_invocation(
    tmp_path, monkeypatch, field, seconds
):
    data = _proof()
    data["profiles"]["cte2"][field] += seconds * 1_000_000
    with pytest.raises(ValueError):
        check.verify_proof(SHA, _installed(tmp_path, monkeypatch, data))


@pytest.mark.parametrize("profile", ["dj2", "cte2", "horizon"])
@pytest.mark.parametrize(
    "fault",
    [
        "absent",
        "wrong_revision",
        "wrong_module",
        "extra_module",
        "bad_slot",
        "wrong_time",
        "empty_snapshot",
    ],
)
def test_profile_drift_prevents_github_call(tmp_path, monkeypatch, profile, fault):
    data = _proof()
    row = data["profiles"][profile]
    if fault == "absent":
        del data["profiles"][profile]
    elif fault == "wrong_revision":
        row["revision"] = "d" * 40
    elif fault == "wrong_module":
        row["modules"]["omk.owner.game_adapter"] = "0" * 64
    elif fault == "extra_module":
        row["modules"]["unexpected"] = "0" * 64
    elif fault == "bad_slot":
        row["slot"] += 1
    elif fault == "wrong_time":
        row["completed"] = row["slot"] - 1
    else:
        row["snapshot"] = ""
    proof = _installed(tmp_path, monkeypatch, data)
    api = Mock(spec=deploy.GitHub)
    with pytest.raises(ValueError):
        deploy.verify_backups(api, SHA, proof)
    api.request.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        "version",
        "stale",
        "future",
        "before_install",
        "duplicate",
        "old_snapshots",
        "missing_commit",
    ],
)
def test_all_profiles_must_be_fresh_and_verifiable(tmp_path, monkeypatch, fault):
    data = _proof()
    if fault == "version":
        data["schema"] = 1
    if fault == "stale":
        data["checked"] -= 3601
    if fault == "future":
        data["checked"] += 2
    if fault == "before_install":
        data["after"] = SLOT + 1
    proof = _installed(tmp_path, monkeypatch, data)
    if fault == "duplicate":
        row = json.dumps(data["profiles"]["cte2"])
        proof.write_text(
            json.dumps(data).replace('"cte2":', f'"cte2": {row}, "cte2":'),
            encoding="utf-8",
        )
    if fault == "old_snapshots":
        data["checked"] += 3600
        monkeypatch.setattr(check.time, "time", lambda: data["checked"])
        proof.write_text(json.dumps(data), encoding="utf-8")
    if fault == "missing_commit":
        monkeypatch.setattr(
            check.subprocess,
            "check_output",
            Mock(side_effect=subprocess.CalledProcessError(1, "git")),
        )
    with pytest.raises(ValueError):
        check.verify_proof(SHA, proof)


def test_pumpkin_report_requires_its_own_scheduled_slot(tmp_path, monkeypatch):
    data = _proof()
    row = data["profiles"]["pumpkin"] = data["profiles"]["horizon"].copy()
    file = _installed(tmp_path, monkeypatch, data)
    with pytest.raises(ValueError):
        check.verify_proof(SHA, file)
    for name in ("slot", "completed"):
        row[name] += 300
    for name in ("trigger", "start", "exit"):
        row[name] += 300_000_000
    data["checked"] += 300
    file = _installed(tmp_path, monkeypatch, data)
    monkeypatch.setattr(check.time, "time", lambda: data["checked"] + 1)
    assert set(check.verify_proof(SHA, file)[1]) == set(check.WITH_PUMPKIN)

"""Enforce release source, artifact and draft-only invariants."""

import json
from dataclasses import replace

import pytest
import yaml

from omk.shared.profiles import PROJECT_ROOT
from scripts.release import launcher_github as gh
from scripts.release.candidate import WINDOWS, verify_set
from scripts.release.launcher_ci import check_event
from tests.fixtures.unit.release.launcher_set import (
    FakeGitHub,
    make_archive,
    release_set_fixture,  # noqa: F401
)


def test_manual_run_cannot_write_or_reuse_tag_push(release_set):
    item = release_set.item
    payload = {"created": True, "forced": False, "deleted": False}
    check_event(item, "workflow_dispatch", "refs/heads/dev", {}, writing=False)
    check_event(item, "push", "refs/tags/" + item.tag, payload, writing=True)
    for event, ref, data in [
        ("workflow_dispatch", "refs/heads/master", {}),
        ("push", "refs/tags/launcher-v1.2.4", payload),
        ("push", "refs/tags/" + item.tag, {**payload, "forced": True}),
    ]:
        with pytest.raises(ValueError):
            check_event(item, event, ref, data, writing=True)
    assert "Исходники" in item.notes(f"## Лаунчер {item.version}\n- Обновление")
    with pytest.raises(ValueError):
        item.notes("## Не выпущено\n- Обновление")
    preview = replace(item, version="1.2.3-dev.1")
    assert preview.preview
    gh.verify_ref(FakeGitHub(preview), preview)
    for version in ("1.2", "01.2.3", "1.2.3+git", "1.2.3-dev.0", "99999.0.0"):
        with pytest.raises(ValueError):
            replace(item, version=version)


def test_release_workflow_permissions_and_architectures():
    workflow = yaml.load(
        (PROJECT_ROOT / ".github/workflows/launcher.yml").read_bytes(),
        Loader=yaml.BaseLoader,
    )
    assert set(workflow["on"]) == {"workflow_dispatch", "push"}
    assert workflow["on"]["push"] == {"tags": ["launcher-v*"]}
    jobs = workflow["jobs"]
    assert workflow["permissions"] == {"contents": "read"}
    assert {
        name: job["permissions"] for name, job in jobs.items() if "permissions" in job
    } == {
        "checks": {"contents": "read", "actions": "read"},
        "draft": {"contents": "write"},
    }
    assert "github.event_name == 'push'" in jobs["draft"]["if"]
    assert jobs["checks"]["uses"] == "./.github/workflows/checks.yml"
    assert jobs["draft"]["needs"] == "verify" and set(jobs["verify"]["needs"]) == {
        "checks",
        "documentation",
        "build",
    }
    assert {
        row["platform"] for row in jobs["build"]["strategy"]["matrix"]["include"]
    } == set(gh.PLATFORMS)


@pytest.mark.parametrize(
    "failure",
    [
        "zip",
        "missing",
        "checksum",
        "version",
        "platform",
        "revision",
        "policy",
        "test",
        "embedded",
        "alias",
        "extra",
    ],
)
def test_corrupt_or_unrelated_materials_are_rejected(release_set, failure):
    ctx = release_set
    item = ctx.item
    archive = ctx.files / item.filename(WINDOWS)
    if failure == "zip":
        archive.write_bytes(b"bad")
    if failure == "missing":
        archive.unlink()
    if failure == "checksum":
        archive.with_suffix(".zip.sha256").write_text("0" * 64)
    if failure in ("version", "platform"):
        sidecar = archive.with_suffix(".release.json")
        data = json.loads(sidecar.read_bytes())
        data[failure] = "other"
        sidecar.write_text(json.dumps(data))
    if failure == "revision":
        item = replace(item, commit="d" * 40)
    if failure == "policy":
        item = replace(item, policy=replace(item.policy, horizon_macos=True))
    if failure in ("test", "embedded"):
        deployment = item.policy.deployment(WINDOWS)
        if failure == "embedded":
            deployment["api_url"] = "http://127.0.0.1:9"
        make_archive(
            item,
            WINDOWS,
            ctx.files,
            ctx.root,
            ctx.work,
            identity=failure != "test",
            deployment=deployment,
        )
    if failure == "alias":
        alias = ctx.files / f"OmkalityCraft-{WINDOWS}.zip"
        alias.unlink()
        alias.write_bytes(b"old")
    if failure == "extra":
        (ctx.files / "extra.txt").touch()
    with pytest.raises((OSError, ValueError)):
        verify_set(item, ctx.files)


def test_reject_bad_policy_and_root(release_set):
    policy = release_set.item.policy
    for changes in (
        {"origin": "https://127.0.0.1"},
        {"origin": "http://example.org"},
        {"download_mirrors": ["https://localhost"]},
        {"windows_signing": "signpath"},
        {"minimum_pack_generations": {}},
    ):
        with pytest.raises(ValueError):
            replace(policy, **changes)
    with pytest.raises(ValueError):
        policy.check_root(b"wrong root")


def test_draft_upload_retry_and_conflicts(release_set, monkeypatch):
    item = release_set.item
    git = FakeGitHub(item)

    def interrupted(client, release_id, path):
        client.upload(release_id, path)
        raise TimeoutError

    monkeypatch.setattr(gh, "_upload", interrupted)
    with pytest.raises(TimeoutError):
        gh.draft(git, item, release_set.files)
    assert git.release["draft"] and git.release["make_latest"] == "false"
    assert "target_commitish" not in git.release
    git.release["target_commitish"] = "master"
    monkeypatch.setattr(gh, "_upload", FakeGitHub.upload)
    for _ in range(2):
        assert gh.draft(git, item, release_set.files) == 1
    assert len(git.release["assets"]) == 12 and len(git.writes) == 1
    git.branch = "c" * 40
    with pytest.raises(ValueError, match="Stale"):
        gh.draft(git, item, release_set.files)
    git.branch = item.commit
    git.release["assets"][0]["digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="Conflicting"):
        gh.draft(git, item, release_set.files)

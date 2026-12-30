"""Verify API publication decisions with no network or container writes."""

import json
from pathlib import Path
from unittest.mock import Mock, call

import pytest
import yaml

from omk.shared.profiles import PROJECT_ROOT
from scripts.ci import api_image as api
from scripts.ci.api_registry import Image, Registry

HEAD = "a" * 40
PREVIOUS = "b" * 40
OLDER = "c" * 40
MASTER = [HEAD, PREVIOUS, OLDER]
INPUTS = "d" * 64
DIGEST = "sha256:" + "e" * 64
TAG = f"sha-{PREVIOUS}"
IMAGE = Image(DIGEST, PREVIOUS, INPUTS)


def setup_plan(monkeypatch, *tags):
    monkeypatch.delenv("FORCE_REBUILD", raising=False)
    monkeypatch.setenv("REVISION", HEAD)
    registry = Mock(spec=Registry)
    registry.tags.return_value = set(tags)
    registry.inspect.return_value = IMAGE
    monkeypatch.setattr(api, "Registry", lambda: registry)
    monkeypatch.setattr(api, "fingerprint", lambda sha: INPUTS)
    git = {
        ("rev-parse", "HEAD"): HEAD,
        ("rev-list", "--first-parent", "origin/master"): "\n".join(MASTER),
        ("rev-parse", f"{PREVIOUS}:{api.WORKFLOW}"): api.LEGACY_WORKFLOW_BLOB,
    }
    monkeypatch.setattr(api, "_git", lambda *args: git[args])
    return registry


def test_reuse_keeps_real_source_and_never_requests_push(monkeypatch, tmp_path):
    registry = setup_plan(monkeypatch, "latest", f"sha-{'f' * 40}", TAG)
    summary = tmp_path / "summary"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setattr(api.sys, "argv", ["api_image", "--publish"])
    api.main()
    registry.inspect.assert_called_once_with(TAG)
    assert not (tmp_path / "output").exists()
    text = summary.read_text(encoding="utf-8")
    assert all(
        value in text for value in ("Reused", HEAD, PREVIOUS, DIGEST, INPUTS, TAG)
    )


def test_newer_master_finishing_first_prevents_duplicate_push(monkeypatch, tmp_path):
    registry = setup_plan(monkeypatch, TAG)
    monkeypatch.setenv("REVISION", OLDER)
    git = api._git
    monkeypatch.setattr(
        api,
        "_git",
        lambda *args: OLDER if args == ("rev-parse", "HEAD") else git(*args),
    )
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    api.main()
    registry.inspect.assert_called_once_with(TAG)


def test_legacy_requires_reviewed_recipe(monkeypatch):
    registry = setup_plan(monkeypatch, TAG)
    registry.inspect.return_value = Image(DIGEST, PREVIOUS, None)
    assert api.select(registry, HEAD, INPUTS, MASTER)[0] == TAG
    monkeypatch.setattr(api, "BUILD_FLAGS", (*api.BUILD_FLAGS, "--build-arg", "X=1"))
    assert api.select(registry, HEAD, INPUTS, MASTER) == (f"sha-{HEAD}", None)


def test_return_to_older_inputs_after_change(monkeypatch):
    registry = setup_plan(monkeypatch, TAG, f"sha-{OLDER}")
    monkeypatch.setattr(
        api, "fingerprint", lambda sha: "0" * 64 if sha == PREVIOUS else INPUTS
    )
    registry.inspect.return_value = Image(DIGEST, OLDER, INPUTS)
    tag, image = api.select(registry, HEAD, INPUTS, MASTER)
    assert tag == f"sha-{OLDER}" and image.revision == OLDER
    registry.inspect.assert_called_once_with(tag)


def test_missing_or_changed_image_requests_build(monkeypatch, tmp_path):
    registry = setup_plan(monkeypatch, TAG)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setattr(api.sys, "argv", ["api_image"])
    registry.inspect.return_value = None
    api.main()
    assert (tmp_path / "output").read_text() == "build=true\n"
    registry.inspect.return_value = Image(DIGEST, PREVIOUS, "0" * 64)
    assert api.select(registry, HEAD, INPUTS, MASTER) == (f"sha-{HEAD}", None)
    registry.tags.return_value = set()
    assert api.select(registry, HEAD, INPUTS, MASTER) == (f"sha-{HEAD}", None)


def test_inconsistent_tag_or_outage_cannot_trigger_push(monkeypatch):
    registry = setup_plan(monkeypatch, TAG)
    registry.inspect.return_value = Image(DIGEST, OLDER, INPUTS)
    with pytest.raises(ValueError, match="revision label"):
        api.main()
    registry.inspect.side_effect = RuntimeError("unavailable")
    with pytest.raises(RuntimeError, match="unavailable"):
        api.main()
    registry.tags.side_effect = RuntimeError("denied")
    with pytest.raises(RuntimeError, match="denied"):
        api.main()


def test_explicit_rebuild_gets_separate_tag_and_takes_priority(monkeypatch):
    forced = TAG + "-rebuild-10-2"
    registry = setup_plan(
        monkeypatch, TAG, forced, TAG + "-rebuild-9-5", TAG + "-rebuild-10-1"
    )
    assert api.select(registry, HEAD, INPUTS, MASTER) == (forced, IMAGE)
    monkeypatch.setenv("FORCE_REBUILD", "true")
    monkeypatch.setenv("GITHUB_RUN_ID", "45")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    assert api.select(registry, HEAD, INPUTS, MASTER) == (
        f"sha-{HEAD}-rebuild-45-1",
        None,
    )


@pytest.mark.parametrize("suffix", ["", "-rebuild-45-1"])
def test_publish_checks_target_and_verifies_buildkit_digest(monkeypatch, suffix):
    registry = Mock(spec=Registry)
    tag = TAG + suffix

    def build(args, *, check):
        assert check and "--push" in args
        assert ("--no-cache" in args) == bool(suffix)
        assert args[args.index("--tag") + 1] == f"{api.IMAGE}:{tag}"
        assert f"io.omkalitycraft.api.inputs.sha256={INPUTS}" in args
        assert f"org.opencontainers.image.revision={PREVIOUS}" in args
        assert f"org.opencontainers.image.source={api.SOURCE}" in args
        assert all(flag in args for flag in api.BUILD_FLAGS)
        metadata = Path(args[args.index("--metadata-file") + 1])
        metadata.write_text(json.dumps({"containerimage.digest": DIGEST}))

    monkeypatch.setattr(api.subprocess, "run", build)
    registry.inspect.side_effect = [None, IMAGE]
    assert api.publish(registry, tag, PREVIOUS, INPUTS) == IMAGE
    assert registry.inspect.call_args_list == [call(tag), call(tag)]
    registry.inspect.side_effect = [IMAGE]
    with pytest.raises(ValueError, match="overwrite"):
        api.publish(registry, tag, PREVIOUS, INPUTS)
    registry.inspect.side_effect = [None, Image("sha256:" + "0" * 64, PREVIOUS, INPUTS)]
    with pytest.raises(ValueError, match="verification"):
        api.publish(registry, tag, PREVIOUS, INPUTS)


def test_workflow_gates_manual_and_automatic_publication():
    workflow = yaml.safe_load((PROJECT_ROOT / api.WORKFLOW).read_text(encoding="utf-8"))
    job = workflow["jobs"]["publish"]
    assert workflow["concurrency"] == {
        "group": "api-package",
        "cancel-in-progress": False,
    }
    for condition in (
        "refs/heads/master",
        "conclusion == 'success'",
        "event == 'push'",
        "head_branch == 'master'",
        "head_repository.full_name == github.repository",
    ):
        assert condition in job["if"]
    manual, checkout, plan, publish = job["steps"]
    assert "workflow_dispatch" in manual["if"]
    assert "branch=master&event=push&head_sha=$REVISION&status=success" in manual["run"]
    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False
    assert plan["id"] == "plan" and "--publish" not in plan["run"]
    assert publish["if"] == "steps.plan.outputs.build == 'true'"
    assert "docker login" in publish["run"] and "--publish" in publish["run"]

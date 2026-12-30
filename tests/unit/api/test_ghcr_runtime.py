"""A deployment check may use only the reviewed GHCR artifact."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from scripts.infrastructure import smoke_api_container as smoke

REVISION = "1" * 40
IMAGE = "ghcr.io/omkality/omkalitycraft-api@sha256:" + "2" * 64
INPUTS = "3" * 64


def _expect(ok, name):
    assert ok, name


def test_reject_stale_pin_before_docker(monkeypatch):
    docker = Mock()
    monkeypatch.setattr(smoke, "fingerprint", lambda ref: ref)
    with pytest.raises(AssertionError, match="ghcr_inputs"):
        smoke._pull_verified_image(docker, _expect, IMAGE, REVISION)
    docker.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "legacy",
        "missing",
        "verified",
        "repository",
        "revision",
        "digest",
        "platform",
        "inputs",
    ],
)
def test_verify_pulled_image_before_running(monkeypatch, change):
    monkeypatch.setattr(smoke, "fingerprint", lambda ref: INPUTS)
    monkeypatch.setattr(smoke, "legacy_producer", lambda ref: change == "legacy")
    labels = {
        "org.opencontainers.image.source": smoke.SOURCE,
        "org.opencontainers.image.revision": REVISION,
    }
    info = {
        "Os": "linux",
        "Architecture": "amd64",
        "RepoDigests": [IMAGE],
        "Config": {"Labels": labels},
    }
    if change not in {"legacy", "missing"}:
        labels["io.omkalitycraft.api.inputs.sha256"] = INPUTS
    if change == "repository":
        labels["org.opencontainers.image.source"] = "https://example.invalid"
    elif change == "revision":
        labels["org.opencontainers.image.revision"] = "4" * 40
    elif change == "inputs":
        labels["io.omkalitycraft.api.inputs.sha256"] = "5" * 64
    elif change == "digest":
        info["RepoDigests"] = []
    elif change == "platform":
        info["Architecture"] = "arm64"
    docker = Mock(return_value=SimpleNamespace(stdout=json.dumps([info])))
    if change in {"legacy", "verified"}:
        smoke._pull_verified_image(docker, _expect, IMAGE, REVISION)
    else:
        with pytest.raises(AssertionError, match="ghcr_digest_platform"):
            smoke._pull_verified_image(docker, _expect, IMAGE, REVISION)
    assert docker.call_args_list == [
        call(["docker", "pull", "--platform", "linux/amd64", IMAGE], timeout=600),
        call(["docker", "image", "inspect", IMAGE]),
    ]

"""Exercise anonymous GHCR reads with in-memory HTTP responses."""

import hashlib
import json
from io import BytesIO
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler
from urllib.response import addinfourl

import pytest

from scripts.ci import api_registry as registry

PACKAGE = "omkality/omkalitycraft-api"
ROOT = f"https://ghcr.io/v2/{PACKAGE}"
TOKEN = "public-test-token"
DOCKER = "application/vnd.docker.distribution.manifest.v2+json"
OCI = "application/vnd.oci.image.manifest.v1+json"


def _reply(data, headers=None):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return addinfourl(BytesIO(raw), headers or {}, ROOT, 200)


def _digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def test_paginated_public_tags_do_not_forward_bearer_on_redirect(monkeypatch):
    monkeypatch.setenv("GHCR_TOKEN", "unused-test-token")
    link = f'</v2/{PACKAGE}/tags/list?n=100&last=one>; rel="next"'
    fetch = Mock(
        side_effect=[
            _reply({"token": TOKEN}),
            _reply({"name": PACKAGE, "tags": ["one"]}, {"Link": link}),
            _reply({"name": PACKAGE, "tags": ["one", "two"]}),
        ]
    )
    monkeypatch.setattr(registry, "urlopen", fetch)
    assert registry.Registry().tags() == {"one", "two"}
    requests = [call.args[0] for call in fetch.call_args_list]
    assert [r.full_url for r in requests] == [
        f"https://ghcr.io/token?service=ghcr.io&scope=repository:{PACKAGE}:pull",
        ROOT + "/tags/list?n=100",
        ROOT + "/tags/list?n=100&last=one",
    ]
    assert not requests[0].has_header("Authorization")
    for request in requests[1:]:
        assert request.get_method() == "GET"
        assert request.get_header("Authorization") == f"Bearer {TOKEN}"
        redirected = HTTPRedirectHandler().redirect_request(
            request, None, 307, "Redirect", {}, "https://cdn.example.invalid/blob"
        )
        assert not redirected.has_header("Authorization")


@pytest.mark.parametrize(
    "target",
    ["https://example.invalid/tags", ROOT + "/tags/list?n=100", "/v2/other/tags/list"],
)
def test_bad_next_page_stops_without_another_request(monkeypatch, target):
    page = {"name": PACKAGE, "tags": ["sha-test"]}
    fetch = Mock(
        side_effect=[
            _reply({"token": TOKEN}),
            _reply(page, {"Link": f'<{target}>; rel="next"'}),
        ]
    )
    monkeypatch.setattr(registry, "urlopen", fetch)
    with pytest.raises(RuntimeError, match="pagination"):
        registry.Registry().tags()
    assert fetch.call_count == 2


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (404, "MANIFEST_UNKNOWN"),
        (404, "NAME_UNKNOWN"),
        (403, "DENIED"),
        (503, "MANIFEST_UNKNOWN"),
    ],
)
def test_only_manifest_unknown_is_absent(monkeypatch, status, code):
    raw = json.dumps({"errors": [{"code": code, "message": TOKEN}]}).encode()
    error = HTTPError(ROOT, status, TOKEN, {}, BytesIO(raw))
    fetch = Mock(side_effect=[_reply({"token": TOKEN}), error])
    monkeypatch.setattr(registry, "urlopen", fetch)
    if status == 404 and code == "MANIFEST_UNKNOWN":
        assert registry.Registry().inspect("missing") is None
    else:
        with pytest.raises(RuntimeError) as failure:
            registry.Registry().inspect("missing")
        assert TOKEN not in str(failure.value)


@pytest.mark.parametrize("failure", ["network", "malformed", "bad_token"])
def test_registry_errors_keep_private_values_out_of_diagnostics(monkeypatch, failure):
    replies = {
        "network": [_reply({"token": TOKEN}), URLError(TOKEN)],
        "malformed": [_reply({"token": TOKEN}), _reply(TOKEN.encode())],
        "bad_token": [_reply({"token": TOKEN + "\r\nOther: header"})],
    }
    monkeypatch.setattr(registry, "urlopen", Mock(side_effect=replies[failure]))
    with pytest.raises(RuntimeError) as error:
        registry.Registry().tags()
    assert TOKEN not in str(error.value)


@pytest.mark.parametrize(
    "case",
    [
        "docker",
        "oci",
        "legacy",
        "source",
        "revision",
        "inputs",
        "null",
        "arch",
        "os",
        "index",
        "layers",
        "schema",
        "manifest_digest",
        "config_digest",
        "config_header",
        "size",
        "missing_blob",
    ],
)
def test_inspect_validates_exact_manifest_and_config_bytes(monkeypatch, case):
    kind = OCI if case == "oci" else DOCKER
    labels = {
        "org.opencontainers.image.source": "https://github.com/omkality/omkalitycraft",
        "org.opencontainers.image.revision": "a" * 40,
        "io.omkalitycraft.api.inputs.sha256": "b" * 64,
    }
    if case == "legacy":
        del labels["io.omkalitycraft.api.inputs.sha256"]
    if case in {"source", "revision"}:
        labels["org.opencontainers.image." + case] = "unexpected"
    if case in {"inputs", "null"}:
        labels["io.omkalitycraft.api.inputs.sha256"] = (
            None if case == "null" else "0" * 63
        )
    config = json.dumps(
        {
            "os": "windows" if case == "os" else "linux",
            "architecture": "arm64" if case == "arch" else "amd64",
            "config": {"Labels": labels},
        },
        indent=2,
    ).encode()
    descriptor = {
        "mediaType": "application/vnd.oci.image.config.v1+json"
        if kind == OCI
        else "application/vnd.docker.container.image.v1+json",
        "size": len(config) + int(case == "size"),
        "digest": _digest(config),
    }
    manifest = json.dumps(
        {
            "mediaType": "application/vnd.oci.image.index.v1+json"
            if case == "index"
            else kind,
            "schemaVersion": 1 if case == "schema" else 2,
            "config": descriptor,
            "layers": {} if case == "layers" else [],
        },
        indent=2,
    ).encode()
    headers = {
        "Content-Type": kind,
        "Docker-Content-Digest": _digest(
            b"wrong" if case == "manifest_digest" else manifest
        ),
    }
    blob = _reply(config.replace(b"  ", b" \t") if case == "config_digest" else config)
    if case == "config_header":
        blob = _reply(config, {"Docker-Content-Digest": _digest(b"wrong")})
    if case == "missing_blob":
        blob = HTTPError(
            ROOT, 404, "", {}, BytesIO(b'{"errors":[{"code":"MANIFEST_UNKNOWN"}]}')
        )
    fetch = Mock(
        side_effect=[_reply({"token": TOKEN}), _reply(manifest, headers), blob]
    )
    monkeypatch.setattr(registry, "urlopen", fetch)
    if case not in {"docker", "oci", "legacy"}:
        with pytest.raises(RuntimeError):
            registry.Registry().inspect("sha-test")
        return
    inputs = None if case == "legacy" else "b" * 64
    assert registry.Registry().inspect("sha-test") == registry.Image(
        _digest(manifest), "a" * 40, inputs
    )
    _, get_manifest, get_blob = [call.args[0] for call in fetch.call_args_list]
    assert get_manifest.full_url == ROOT + "/manifests/sha-test"
    assert kind in get_manifest.get_header("Accept")
    assert get_blob.full_url == ROOT + "/blobs/" + _digest(config)
    assert get_blob.get_header("Authorization") == f"Bearer {TOKEN}"
    assert "Authorization" not in get_blob.headers

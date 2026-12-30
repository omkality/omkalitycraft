"""Read and verify public OmkalityCraft API images without Docker credentials."""

import hashlib
import json
import re
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

REPOSITORY = "omkality/omkalitycraft-api"
ROOT = f"https://ghcr.io/v2/{REPOSITORY}"
TOKEN_URL = f"https://ghcr.io/token?service=ghcr.io&scope=repository:{REPOSITORY}:pull"
TAGS = ROOT + "/tags/list"
TAG = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}")
CONFIG_TYPES = {
    "application/vnd.docker.distribution.manifest.v2+json": "application/vnd.docker.container.image.v1+json",
    "application/vnd.oci.image.manifest.v1+json": "application/vnd.oci.image.config.v1+json",
}
INPUTS = "io.omkalitycraft.api.inputs.sha256"
MAX_BYTES = 4 * 1024 * 1024
_REQUEST_ERRORS = (OSError, HTTPException, ValueError, RecursionError)


@dataclass(frozen=True)
class Image:
    """Verified manifest digest and build labels, including pre-input-hash images."""

    digest: str
    revision: str
    inputs: str | None


def _require(ok, message):
    if not ok:
        raise RuntimeError(f"GHCR: {message}")


def _get(url, token=None, *, manifest=False):
    accept = ", ".join(CONFIG_TYPES) if manifest else "*/*"
    request = Request(url, headers={"Accept": accept})
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read(MAX_BYTES + 1)
            _require(len(raw) <= MAX_BYTES, "oversized response")
            data = json.loads(raw)
            _require(isinstance(data, dict), "expected a JSON object")
            if manifest and response.status == 404:
                match data.get("errors"):
                    case [{"code": "MANIFEST_UNKNOWN"}]:
                        return None
            _require(response.status == 200, "unexpected HTTP status")
            return data, raw, response.headers
    except _REQUEST_ERRORS:
        # Redirect URLs can contain signed CDN parameters. Do not expose them.
        raise RuntimeError("GHCR: request or JSON decoding failed") from None


def _labels(config):
    _require(
        config.get("os") == "linux" and config.get("architecture") == "amd64",
        "unexpected platform",
    )
    settings = config.get("config")
    labels = settings.get("Labels") if isinstance(settings, dict) else None
    _require(isinstance(labels, dict), "missing image labels")
    _require(
        labels.get("org.opencontainers.image.source")
        == "https://github.com/omkality/omkalitycraft",
        "unexpected image source",
    )
    revision = labels.get("org.opencontainers.image.revision")
    inputs = labels.get(INPUTS)
    _require(
        isinstance(revision, str) and re.fullmatch("[a-f0-9]{40}", revision),
        "invalid image revision",
    )
    if INPUTS in labels:
        _require(
            isinstance(inputs, str) and re.fullmatch("[a-f0-9]{64}", inputs),
            "invalid input hash",
        )
    return revision, inputs


class Registry:
    """Read tags and single-platform manifests using anonymous pull access only."""

    def __init__(self):
        self._token = None

    def _fetch(self, url, *, manifest=False):
        if self._token is None:
            data, _, _ = _get(TOKEN_URL)
            token = data.get("token")
            _require(
                isinstance(token, str) and re.fullmatch(r"[a-zA-Z0-9._~+/-]+=*", token),
                "invalid pull token",
            )
            self._token = token
        return _get(url, self._token, manifest=manifest)

    def tags(self) -> set[str]:
        """Follow pagination links only within the configured package."""
        tags = set()
        visited = set()
        url = TAGS + "?n=100"
        while url not in visited and len(visited) < 1000:
            visited.add(url)
            data, _, headers = self._fetch(url)
            batch = data.get("tags")
            _require(
                data.get("name") == REPOSITORY
                and isinstance(batch, list)
                and all(isinstance(t, str) and TAG.fullmatch(t) for t in batch),
                "invalid tag listing",
            )
            tags.update(batch)
            link = headers.get("Link")
            if link is None:
                return tags
            match = re.fullmatch(r'<([^<>\s#]+)>;\s*rel=(?:"next"|next)', link.strip())
            _require(match, "invalid pagination link")
            try:
                url = urljoin(url, match[1])
            except ValueError:
                raise RuntimeError("GHCR: invalid pagination link") from None
            _require(url.partition("?")[0] == TAGS, "unexpected pagination target")
        raise RuntimeError("GHCR: invalid pagination sequence")

    def inspect(self, tag: str) -> Image | None:
        """Verify both response bodies, returning None only for a missing manifest."""
        _require(TAG.fullmatch(tag), "invalid tag")
        result = self._fetch(f"{ROOT}/manifests/{tag}", manifest=True)
        if result is None:
            return None
        manifest, raw, headers = result
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        _require(
            headers.get("Docker-Content-Digest") == digest, "manifest digest mismatch"
        )
        kind = headers.get("Content-Type", "").partition(";")[0]
        descriptor = manifest.get("config")
        _require(
            kind in CONFIG_TYPES
            and manifest.get("mediaType", kind) == kind
            and manifest.get("schemaVersion") == 2
            and isinstance(manifest.get("layers"), list)
            and isinstance(descriptor, dict)
            and descriptor.get("mediaType") == CONFIG_TYPES[kind]
            and type(descriptor.get("size")) is int,
            "expected one schema 2 image manifest",
        )
        blob = descriptor.get("digest")
        _require(
            isinstance(blob, str) and re.fullmatch("sha256:[a-f0-9]{64}", blob),
            "invalid config digest",
        )
        config, raw, headers = self._fetch(f"{ROOT}/blobs/{blob}")
        _require(
            len(raw) == descriptor.get("size")
            and headers.get("Docker-Content-Digest", blob) == blob
            and "sha256:" + hashlib.sha256(raw).hexdigest() == blob,
            "config digest or size mismatch",
        )
        return Image(digest, *_labels(config))

"""Test dependencies for install case paths."""

import contextlib
import json
import shutil
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from launcher.install import (
    Installer,
    ReleaseClient,
    current_platform,
)
from launcher.releases import Release
from omk.distribution.publish import build_release
from tests.fixtures.http import serve
from tests.fixtures.unit.launcher import signed_install

repository = signed_install.repository


type CaseInstall = tuple[
    Installer,
    Callable[..., AbstractContextManager[tuple[Release, list[tuple[str, int]]]]],
]


@pytest.fixture
def case_install(
    repository: tuple[Path, Path, dict[str, Any], dict[str, str], Ed25519PrivateKey],
    tmp_path: Path,
) -> CaseInstall:
    _, original, envelope, keys, key = repository
    installer = Installer(
        tmp_path / "portable", ReleaseClient("http://127.0.0.1", keys)
    )

    @contextlib.contextmanager
    def generation(
        name: str,
        payload: bytes,
        version: str,
        *,
        pack_id: str = "dj2",
        served_payload: bytes | None = None,
    ) -> Generator[tuple[Release, list[tuple[str, int]]]]:
        root = tmp_path / f"generation-{version}"
        files = root / "releases" / pack_id / current_platform() / "files"
        shutil.copytree(original, files)
        path = files / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        signed = build_release(
            files,
            pack_id=pack_id,
            version=version,
            minecraft="1.12.2",
            platform=current_platform(),
            launch=envelope["manifest"]["launch"],
            key=key,
        )
        (files.parent / "manifest.json").write_text(json.dumps(signed))
        if served_payload is not None:
            path.write_bytes(served_payload)
        with serve(root) as (url, requests):
            installer.client = ReleaseClient(url, keys)
            release = installer.client.fetch(pack_id)
            requests.clear()
            yield release, requests

    return installer, generation

"""Offline release preparation. Private signing keys never belong to the CDN."""

import errno
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from packaging.version import Version
from securesystemslib.signer import CryptoSigner
from tuf.api.metadata import (
    Metadata,
    MetaFile,
    Root,
    Snapshot,
    TargetFile,
    Targets,
    Timestamp,
)

from launcher.install import current_platform
from launcher.releases import PLATFORMS, safe_path, sha256_file
from launcher.update.update_sources import github_asset_url as validate_github_asset_url
from launcher.updater import MAX_ARCHIVE, LauncherUpdater


def _signer(folder: Path, role: str, *, create: bool = True) -> CryptoSigner:
    path = folder / f"{role}.pem"
    if create and not path.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        # mkstemp opens exclusively with mode 0600. A concurrent reader sees
        # the name only after the key is complete, and an existing key wins.
        descriptor, name = tempfile.mkstemp(prefix=f".{role}-", dir=folder)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(
                    key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption(),
                    )
                )
                file.flush()
                os.fsync(file.fileno())
            with suppress(FileExistsError):
                os.link(name, path)
                _sync_directory(folder)
        finally:
            Path(name).unlink(missing_ok=True)
    return CryptoSigner(
        serialization.load_pem_private_key(path.read_bytes(), password=None)
    )


@contextmanager
def _publication_lock(repository: Path) -> Generator[None]:
    # Keep one stable inode beside the public tree, including on first publish.
    repository.parent.mkdir(parents=True, exist_ok=True)
    with repository.with_name(f".{repository.name}.publish.lock").open("a+b") as lock:
        if sys.platform == "win32":
            import msvcrt  # noqa: PLC0415

            deadline = time.monotonic() + 900
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno != errno.EACCES or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield  # Closing the descriptor releases the OS lock, including on exit.


def _sync_directory(directory: Path) -> None:
    if os.name != "nt":
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _publish_bytes(path: Path, data: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _published_targets(
    metadata: Path, root: Metadata[Root]
) -> tuple[int, dict[str, TargetFile]]:
    try:
        blob = (metadata / "timestamp.json").read_bytes()
    except FileNotFoundError:
        return 1, {}
    timestamp = Metadata.from_bytes(blob)
    root.verify_delegate("timestamp", timestamp)
    snapshot_info = cast("Timestamp", timestamp.signed).snapshot_meta
    data = (metadata / f"{snapshot_info.version}.snapshot.json").read_bytes()
    snapshot_info.verify_length_and_hashes(data)
    snapshot = Metadata.from_bytes(data)
    root.verify_delegate("snapshot", snapshot)
    targets_info = cast("Snapshot", snapshot.signed).meta["targets.json"]
    data = (metadata / f"{targets_info.version}.targets.json").read_bytes()
    targets_info.verify_length_and_hashes(data)
    targets = Metadata.from_bytes(data)
    root.verify_delegate("targets", targets)
    counter = max(
        timestamp.signed.version, snapshot.signed.version, targets.signed.version
    )
    return counter + 1, dict(cast("Targets", targets.signed).targets)


def _target_custom(
    version: str, entrypoint: str, platform: str, asset_url: str | None
) -> dict[str, str]:
    custom = {"version": version, "entrypoint": entrypoint}
    if asset_url is not None:
        custom["github_asset_url"] = validate_github_asset_url(
            asset_url, version, platform
        )
    return custom


def publish_update(
    repository: Path,
    keys: Path,
    archive: Path,
    version: str,
    entrypoint: str,
    *,
    platform: str | None = None,
    now: datetime | None = None,
    github_asset_url: str | None = None,
    trusted_root_sha256: str | None = None,
) -> Path:
    """Retain other targets. A pinned root requires an existing channel and role keys."""
    import zipfile  # noqa: PLC0415

    repository = repository.resolve()
    if keys.resolve().is_relative_to(repository):
        raise ValueError("Private signing keys must be outside the public repository")
    platform = platform or current_platform()
    if platform not in PLATFORMS or archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("Unsupported platform or archive size")
    Version(version)
    custom = _target_custom(version, entrypoint, platform, github_asset_url)
    safe_path(entrypoint)
    with zipfile.ZipFile(archive) as bundle:
        LauncherUpdater._validate_zip(bundle.infolist())
        if entrypoint not in bundle.namelist():
            raise ValueError("Entrypoint missing from bundle")
    now = now or datetime.now(UTC)
    with _publication_lock(repository):
        return _publish(
            repository,
            keys,
            archive,
            version,
            platform,
            now,
            custom,
            trusted_root_sha256,
        )


def _signing_context(
    metadata: Path, keys: Path, now: datetime, trusted_root_sha256: str | None
) -> tuple[Path, dict[str, CryptoSigner], int, dict[str, TargetFile]]:
    if trusted_root_sha256 is None:
        # Only a new channel may generate keys. A second signing machine can
        # use the independently pinned public root instead of the private one.
        initialize = not any(metadata.glob("*.json"))
        if not initialize and not (keys / "root.pem").is_file():
            raise ValueError("Use --trusted-root-sha256 for an existing TUF channel")
        signers = {
            role: _signer(keys, role, create=initialize)
            for role in ["root", "targets", "snapshot", "timestamp"]
        }
        root_path = _root(metadata, signers, now)
    else:
        # A routine offline release must never initialize a new channel, generate
        # missing keys or require the private root key on the signing machine.
        root_path = metadata / "1.root.json"
        if (
            set(metadata.glob("*.root.json")) != {root_path}
            or sha256_file(root_path) != trusted_root_sha256
        ):
            raise ValueError("Expected the pinned, unrotated TUF root")
        signers = {
            role: _signer(keys, role, create=False)
            for role in ["targets", "snapshot", "timestamp"]
        }
    root = Metadata.from_file(str(root_path))
    if not root.signed.consistent_snapshot:
        raise ValueError("TUF publication requires consistent snapshots")
    counter, retained = _published_targets(metadata, root)
    if trusted_root_sha256 is not None:
        if not retained or root.signed.is_expired(now):
            raise ValueError("Expected an existing channel and valid TUF root")
        for role, signer in signers.items():
            spec = root.signed.roles[role]
            if spec.threshold != 1 or signer.public_key.keyid not in spec.keyids:
                raise ValueError(f"Untrusted TUF signer for {role}")
    return root_path, signers, counter, retained


def _publish(
    repository: Path,
    keys: Path,
    archive: Path,
    version: str,
    platform: str,
    now: datetime,
    custom: dict[str, str],
    trusted_root_sha256: str | None,
) -> Path:
    metadata = repository / "metadata"
    metadata.mkdir(parents=True, exist_ok=True)
    root_path, signers, counter, retained = _signing_context(
        metadata, keys, now, trusted_root_sha256
    )
    target_name = f"{platform}/launcher.zip"
    digest = sha256_file(archive)
    _validate_version(retained.get(target_name), version, digest)
    storage_name = f"{platform}/{digest}.launcher.zip"
    destination = repository / "targets" / storage_name
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    if not destination.exists() or sha256_file(destination) != digest:
        try:
            with archive.open("rb") as source, temporary.open("wb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
                output.flush()
                os.fsync(output.fileno())
            if sha256_file(temporary) != digest:
                raise ValueError("Launcher archive changed during publication")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    _sync_directory(destination.parent)
    _sync_directory(destination.parent.parent)
    target = TargetFile.from_file(target_name, str(destination), ["sha256"])
    target.unrecognized_fields["custom"] = custom
    retained[target_name] = target
    targets = Metadata(
        Targets(version=counter, expires=now + timedelta(days=90), targets=retained)
    )
    targets.sign(signers["targets"])
    snapshot = Metadata(
        Snapshot(
            version=counter,
            expires=now + timedelta(days=90),
            meta={
                "targets.json": MetaFile.from_data(
                    counter, targets.to_bytes(), ["sha256"]
                )
            },
        )
    )
    snapshot.sign(signers["snapshot"])
    timestamp = Metadata(
        Timestamp(
            version=counter,
            expires=now + timedelta(days=30),
            snapshot_meta=MetaFile.from_data(counter, snapshot.to_bytes(), ["sha256"]),
        )
    )
    timestamp.sign(signers["timestamp"])
    for name, data in [
        ("targets", targets.to_bytes()),
        ("snapshot", snapshot.to_bytes()),
    ]:
        _publish_bytes(metadata / f"{counter}.{name}.json", data)
        _publish_bytes(metadata / f"{name}.json", data)
    _publish_bytes(
        repository / "release.json",
        json.dumps(
            {"version": version, "platform": platform, "metadata_version": counter}
        ).encode(),
    )
    _sync_directory(metadata)
    _sync_directory(repository)
    _publish_bytes(metadata / "timestamp.json", timestamp.to_bytes())
    _sync_directory(metadata)
    return root_path


def _root(metadata: Path, signers: dict[str, CryptoSigner], now: datetime) -> Path:
    roots = [
        path
        for path in metadata.glob("*.root.json")
        if re.fullmatch(r"[1-9][0-9]*\.root\.json", path.name)
    ]
    root_path = (
        max(roots, key=lambda path: int(path.name.split(".")[0]))
        if roots
        else metadata / "1.root.json"
    )
    if not root_path.exists():
        root = Root(
            version=1, expires=now + timedelta(days=1095), consistent_snapshot=True
        )
        for role, signer in signers.items():
            root.add_key(signer.public_key, role)
        document = Metadata(root)
        document.sign(signers["root"])
        _publish_bytes(root_path, document.to_bytes())
        _sync_directory(metadata)
    else:
        # Key rotation is a separate explicit operation, never an accidental overwrite.
        root = Metadata.from_file(str(root_path)).signed
        for role, signer in signers.items():
            if signer.public_key.keyid not in root.roles[role].keyids:
                raise ValueError("Signing key differs from the trusted root")
    return root_path


def _validate_version(
    previous_target: TargetFile | None, version: str, digest: str
) -> None:
    if previous_target is not None and Version(version) < Version(
        previous_target.custom["version"]
    ):
        raise ValueError("Refusing to publish an older launcher")
    if (
        previous_target is not None
        and Version(version) == Version(previous_target.custom["version"])
        and previous_target.hashes["sha256"] != digest
    ):
        raise ValueError("Changed launcher contents require a new version")

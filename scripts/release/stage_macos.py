"""Fetch public release inputs online, then sign Mac artifacts offline."""

import argparse
import hashlib
import json
import re
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tuf.api.metadata import Metadata
from tuf.ngclient import Updater
from tuf.ngclient.config import UpdaterConfig

from launcher.horizon_profile import HORIZON, HORIZON_MACOS_MINIMUM
from launcher.paths import bundle_entrypoint
from launcher.releases import MAX_MANIFEST_BYTES, Release, read_release, sha256_file
from launcher.update.update_sources import GITHUB_RELEASES, github_asset_url
from omk.accounts.drasl import DraslClient
from omk.distribution.publish import build_release
from omk.distribution.updates import publish_update
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.check_macos import CHECKS
from scripts.release.release_materials import verify_materials

MAC = "macos-arm64"
TRUST = PROJECT_ROOT / "launcher/assets/release-keys.json"


@contextmanager
def _new_output(output: Path) -> Generator[Path]:
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "ready"
        stage.mkdir(mode=0o700)
        yield stage
        stage.rename(output)


def _horizon(public: Path, platform: str) -> Release:
    release = read_release(
        (public / f"{platform}.json").read_bytes(), json.loads(TRUST.read_bytes())
    )
    if (release.pack_id, release.platform) != (HORIZON.id, platform):
        raise ValueError("Unexpected Horizon manifest")
    return release


def _fetch(client: DraslClient, path: str) -> bytes:
    with client._opener.open(client.base_url + path, timeout=30) as response:
        data = response.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("Release metadata is too large")
    return data


def fetch_public(candidate: Path, output: Path) -> None:
    """Save only verified public data. No signing material is needed for this step."""
    settings = json.loads(candidate.read_bytes())
    client = DraslClient(settings["origin"], timeout=30)
    if not client.base_url.startswith("https://"):
        raise ValueError("Release metadata requires HTTPS")
    url = "/updates/metadata/"
    root = _fetch(client, url + "1.root.json")
    if hashlib.sha256(root).hexdigest() != settings["tuf_root_sha256"]:
        raise ValueError("Untrusted TUF root")
    with _new_output(output) as stage, TemporaryDirectory() as work:
        updater = Updater(
            work,
            client.base_url + url,
            bootstrap=root,
            config=UpdaterConfig(max_root_rotations=32),
        )
        updater.refresh()
        if (Path(work) / "root.json").read_bytes() != root:
            raise ValueError("Review the rotated TUF root before signing")
        for platform in ("windows-x64", "linux-x64", MAC):
            if updater.get_targetinfo(f"{platform}/launcher.zip") is None:
                raise ValueError(f"Missing launcher target for {platform}")
            try:
                data = _fetch(client, f"/releases/horizon/{platform}/manifest")
            except HTTPError as exc:
                exc.close()
                if platform != MAC or exc.code != 404:
                    raise
                (stage / "first-mac-pack").touch()
            else:
                (stage / f"{platform}.json").write_bytes(data)
                _horizon(stage, platform)
        for name in ("root", "timestamp", "snapshot", "targets"):
            shutil.copyfile(Path(work) / f"{name}.json", stage / f"{name}.json")


def _generation(public: Path) -> int:
    if (public / "first-mac-pack").is_file() and not (public / f"{MAC}.json").exists():
        return 0
    generation = _horizon(public, MAC).generation
    if generation is None:
        raise ValueError("Missing Mac pack generation")
    return generation


def verify_current(candidate: Path, public: Path) -> None:
    """Reject stale signing inputs if a different release appeared while offline."""
    with TemporaryDirectory() as work:
        fresh = Path(work) / "public"
        fetch_public(candidate, fresh)
        for path in fresh.iterdir():
            saved = public / path.name
            if not saved.is_file() or sha256_file(saved) != sha256_file(path):
                raise ValueError(
                    "The live channel changed. Refresh inputs and sign again."
                )
        if _generation(public) != _generation(fresh):
            raise ValueError("The live Horizon generation changed")


def stage_horizon(
    public: Path,
    source: Path,
    private_key: Path,
    version: str,
    generation: int,
    output: Path,
) -> None:
    """Sign the tested client for the shared project server without changing the trust store."""
    source = source.resolve(strict=True)
    files = source / "files"
    reference = _horizon(public, "linux-x64")
    launch = json.loads((source / "launch.json").read_bytes())
    if launch != reference.launch or launch != _horizon(public, "windows-x64").launch:
        raise ValueError("The server must match the signed Windows and Linux profiles")
    if generation != _generation(public) + 1:
        raise ValueError("Expected the next Mac pack generation")
    if generation > 1 and version == _horizon(public, MAC).version:
        raise ValueError("Choose a new pack version")
    if private_key.resolve().is_relative_to(source) or output.resolve().is_relative_to(
        source
    ):
        raise ValueError("Keep signing material and output outside the pack")
    if files.is_symlink() or any(
        p.is_symlink()
        or p.name.startswith(".")
        or p.suffix.lower() in {".pem", ".key"}
        or p.relative_to(files).parts[0] != "horizon"
        for p in files.rglob("*")
    ):
        raise ValueError("Unexpected private or linked file in Horizon pack")
    key = serialization.load_pem_private_key(private_key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Expected an existing Ed25519 release key")
    with _new_output(output) as stage:
        pack = stage / "cdn/releases/horizon" / MAC
        shutil.copytree(files, pack / "files", copy_function=shutil.copy)
        envelope = build_release(
            pack / "files",
            pack_id=HORIZON.id,
            loader="horizon",
            platform=MAC,
            version=version,
            minecraft=HORIZON.minecraft,
            key=key,
            minimum_launcher_version=HORIZON_MACOS_MINIMUM,
            generation=generation,
            launch=launch,
        )
        manifest = json.dumps(envelope, ensure_ascii=False).encode()
        read_release(manifest, json.loads(TRUST.read_bytes()))
        (pack / "manifest.json").write_bytes(manifest)


def _copy_channel(public: Path, repository: Path) -> None:
    metadata = repository / "metadata"
    metadata.mkdir(parents=True)
    shutil.copyfile(public / "root.json", metadata / "1.root.json")
    shutil.copyfile(public / "timestamp.json", metadata / "timestamp.json")
    for role in ("snapshot", "targets"):
        data = (public / f"{role}.json").read_bytes()
        doc = Metadata.from_bytes(data)
        if doc.signed.type != role or doc.signed.is_expired():
            raise ValueError(f"Invalid or expired {role} metadata")
        (metadata / f"{int(doc.signed.version)}.{role}.json").write_bytes(data)
    if Metadata.from_bytes(
        (metadata / "timestamp.json").read_bytes()
    ).signed.is_expired():
        raise ValueError("Expired timestamp, refresh the public metadata")


def stage_launcher(
    public: Path, report: Path, keys: Path, accepted_sha256: str, output: Path
) -> None:
    """Stage GitHub assets and the signed CDN delta for the accepted archive only."""
    record = json.loads(report.read_bytes())
    version = record["version"]
    filename = f"OmkalityCraft-{version}-{MAC}.zip"
    url = github_asset_url(
        f"{GITHUB_RELEASES}launcher-v{version}/{filename}", version, MAC
    )
    if (
        record["kind"] != "candidate"
        or record["dirty"] is not False
        or record["platform"] != MAC
        or record["archive"] != filename
        or record["checks"] != list(CHECKS)
        or not re.fullmatch(r"[a-f0-9]{40}", record["commit"])
        or not re.fullmatch(r"[a-f0-9]{64}", record.get("tuf_root_sha256") or "")
        or not re.fullmatch(r"[a-f0-9]{64}", accepted_sha256)
        or record["sha256"] != accepted_sha256
    ):
        raise ValueError("Expected the accepted Mac candidate and its exact SHA-256")
    floor = record["minimum_pack_generations"].get(HORIZON.id)
    if floor is not None:
        if floor < 1 or _generation(public) < floor:
            raise ValueError("The required signed Horizon pack is unavailable")
        _horizon(public, MAC).require_launcher(version)
    archive = report.parent / "bundle" / filename
    with _new_output(output) as stage:
        github = stage / "github"
        github.mkdir()
        for item in (
            archive,
            archive.with_suffix(".release.json"),
            archive.with_suffix(".zip.sha256"),
        ):
            shutil.copyfile(item, github / item.name)
        checked = github / filename
        if verify_materials(checked, version, MAC)["sha256"] != accepted_sha256:
            raise ValueError("The accepted launcher archive has changed")
        shutil.copyfile(checked, github / f"OmkalityCraft-{MAC}.zip")
        repository = stage / "cdn/updates"
        _copy_channel(public, repository)
        metadata = repository / "metadata"
        previous = set(metadata.iterdir())
        publish_update(
            repository,
            keys,
            checked,
            version,
            bundle_entrypoint(MAC),
            platform=MAC,
            github_asset_url=url,
            trusted_root_sha256=record["tuf_root_sha256"],
        )
        if (
            sha256_file(repository / f"targets/{MAC}/{accepted_sha256}.launcher.zip")
            != accepted_sha256
        ):
            raise ValueError("Staged archive differs from the accepted file")
        # Export a delta. Never overwrite the public root, older snapshots or other ZIPs.
        for path in previous - {metadata / "timestamp.json"}:
            path.unlink()
        (repository / "release.json").unlink()
        (repository.parent / ".updates.publish.lock").unlink()
        (stage / "acceptance.json").write_text(
            json.dumps(
                {
                    "commit": record["commit"],
                    "accepted_sha256": accepted_sha256,
                    "previous_timestamp_sha256": sha256_file(public / "timestamp.json"),
                    "version": version,
                    "platform": MAC,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


def main() -> None:
    """Prepare a fresh local directory. Uploads and activation are separate operations."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    fetch = commands.add_parser("fetch", help="Download public inputs while online")
    fetch.add_argument("--candidate", required=True, type=Path)
    verify = commands.add_parser(
        "verify-current", help="Check for newer live releases before uploading"
    )
    verify.add_argument("--candidate", required=True, type=Path)
    pack = commands.add_parser("horizon", help="Sign the Mac client offline")
    pack.add_argument("--source", required=True, type=Path)
    pack.add_argument("--private-key", required=True, type=Path)
    pack.add_argument("--version", required=True)
    pack.add_argument("--generation", required=True, type=int)
    launcher = commands.add_parser(
        "launcher", help="Sign a manually accepted Mac launcher offline"
    )
    launcher.add_argument("--report", required=True, type=Path)
    launcher.add_argument("--keys-dir", required=True, type=Path)
    launcher.add_argument("--accepted-sha256", required=True)
    for cmd in (fetch, pack, launcher):
        cmd.add_argument("--output", type=Path, required=True)
    for cmd in (pack, launcher, verify):
        cmd.add_argument("--public", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "fetch":
        fetch_public(args.candidate, args.output)
    elif args.action == "verify-current":
        verify_current(args.candidate, args.public)
        print("Публичные версии не изменились.")
        return
    elif args.action == "horizon":
        stage_horizon(
            args.public,
            args.source,
            args.private_key,
            args.version,
            args.generation,
            args.output,
        )
    else:
        stage_launcher(
            args.public, args.report, args.keys_dir, args.accepted_sha256, args.output
        )
    print(f"Готово локально в {args.output}. Публикация не выполнялась.")


if __name__ == "__main__":
    main()

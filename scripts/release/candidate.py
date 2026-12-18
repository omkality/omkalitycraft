"""Bind portable archives to a reviewed commit, version and public build policy."""

import hashlib
import ipaddress
import json
import plistlib
import re
import shutil
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from packaging.version import Version
from PyInstaller.archive.readers import CArchiveReader
from tuf.api.metadata import Metadata, Root

from launcher.download_mirrors import mirror_origins
from launcher.paths import MACOS_RUNTIME, bundle_entrypoint, runtime_directory
from launcher.releases import generation_floors, sha256_file
from launcher.version import VERSION
from omk.accounts.drasl import DraslClient
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.record_deployment import PLATFORMS, WEB
from scripts.release.release_materials import verify_materials

MAC = "macos-arm64"
WINDOWS = "windows-x64"
TRUST = PROJECT_ROOT / "launcher/assets/release-keys.json"


def _origin(value: str) -> None:
    parts = urlsplit(DraslClient(value).base_url)
    host = (parts.hostname or "").rstrip(".")
    try:
        private = not ipaddress.ip_address(host).is_global
    except ValueError:
        private = "." not in host or host.endswith(
            (".localhost", ".local", ".test", ".invalid", ".example")
        )
    if private or parts.scheme != "https" or value != "https://" + parts.netloc:
        raise ValueError("A public HTTPS origin without a path is required")


@dataclass(frozen=True)
class Policy:
    """Owner-provided public inputs, checked independently on every OS."""

    origin: str
    tuf_root_sha256: str
    minimum_pack_generations: dict[str, int]
    download_mirrors: list[str]
    horizon_macos: bool
    windows_signing: str
    platform_minimums: dict[str, dict[str, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _origin(self.origin)
        if not re.fullmatch("[a-f0-9]{64}", self.tuf_root_sha256):
            raise ValueError("Expected an independently pinned public root")
        if set(generation_floors(self.minimum_pack_generations)) != {
            "dj2",
            "cte2",
            "pumpkin",
            "horizon",
        }:
            raise ValueError("Specify the four verified pack floors")
        if type(self.horizon_macos) is not bool or self.windows_signing not in {
            "unsigned",
            "signpath",
        }:
            raise ValueError("Review native release options")
        if self.windows_signing == "signpath":
            raise ValueError(
                "SignPath approval and post-signature packaging are not connected yet"
            )
        if not isinstance(self.platform_minimums, dict):
            raise ValueError("Expected platform-specific pack minimums")
        for platform, floors in self.platform_minimums.items():
            if platform not in PLATFORMS:
                raise ValueError("Unsupported pack platform")
            for pack, minimum in generation_floors(floors).items():
                if (
                    pack not in self.minimum_pack_generations
                    or minimum < self.minimum_pack_generations[pack]
                    or (
                        platform == MAC and pack == "horizon" and not self.horizon_macos
                    )
                ):
                    raise ValueError(
                        "Cannot weaken a pack minimum or enable a disabled profile"
                    )
        if list(mirror_origins(self.download_mirrors)) != self.download_mirrors:
            raise ValueError("Specify unique mirror origins")
        for mirror in self.download_mirrors:
            _origin(mirror)

    def check_root(self, data: bytes) -> None:
        """Accept only the existing pinned, self-signed, consistent root."""
        if hashlib.sha256(data).hexdigest() != self.tuf_root_sha256:
            raise ValueError("Unexpected root digest")
        root = Metadata.from_bytes(data)
        if (
            not isinstance(root.signed, Root)
            or root.signed.version != 1
            or not root.signed.consistent_snapshot
            or root.signed.is_expired()
        ):
            raise ValueError("Review the current public root")
        root.verify_delegate("root", root)

    def deployment(self, platform: str) -> dict:
        """Expected values inside the executable, including per-platform profiles."""
        floors = self.minimum_pack_generations | self.platform_minimums.get(
            platform, {}
        )
        if platform == MAC and not self.horizon_macos:
            del floors["horizon"]
        return {
            "auth_url": self.origin,
            "api_url": self.origin,
            "download_mirrors": self.download_mirrors,
            "minimum_pack_generations": floors,
            "send_client_reports": True,
            "pumpkin_preview_port": None,
            "include_pumpkin": True,
            "include_horizon": "horizon" in floors,
            "horizon_preview": False,
        }


@dataclass(frozen=True)
class Candidate:
    """A public release identity. A native test bundle has no such identity."""

    version: str
    commit: str
    policy: Policy

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}(?:-dev\.[1-9]\d*)?",
            self.version,
            re.ASCII,
        ):
            raise ValueError("Expected X.Y.Z or X.Y.Z-dev.N")
        if max(Version(self.version).release) > 65535 or not re.fullmatch(
            "[a-f0-9]{40}", self.commit
        ):
            raise ValueError("Invalid PE version or Git revision")

    @property
    def tag(self) -> str:
        """Exact tag used by the launcher and TUF download policy."""
        return "launcher-v" + self.version

    @property
    def preview(self) -> bool:
        """Only stable versions are eligible for TUF."""
        return Version(self.version).is_prerelease

    @property
    def identity(self) -> dict[str, str]:
        """Bind even the Mac one-file build to the approved inputs."""
        encoded = json.dumps(asdict(self.policy), sort_keys=True).encode()
        return {
            "commit": self.commit,
            "policy_sha256": hashlib.sha256(encoded).hexdigest(),
            "kind": "launcher",
        }

    def filename(self, platform: str) -> str:
        """Canonical immutable release asset name."""
        if platform not in PLATFORMS:
            raise ValueError("Unsupported release platform")
        return f"OmkalityCraft-{self.version}-{platform}.zip"

    def notes(self, changelog: str) -> str:
        """Require one Russian entry dedicated to this exact source version."""
        title = f"## Лаунчер {self.version}"
        sections = re.split(r"(?m)^(?=## )", changelog)
        entries = [
            s.removeprefix(title).strip()
            for s in sections
            if s.startswith(title + "\n")
        ]
        if (
            self.version != VERSION
            or len(entries) != 1
            or not re.search("[а-яА-ЯёЁ]", entries[0])
        ):
            raise ValueError(
                "Version differs from launcher/version.py or the Russian changelog"
            )
        label = (
            "Предрелиз для проверки владельцем."
            if self.preview
            else "Переносимый лаунчер для Windows x64, Linux x64 и macOS Apple Silicon."
        )
        signing = "Windows EXE без подписи издателя."
        return (
            f"{label}\n\n{entries[0]}\n\nСкачайте ZIP для своей системы и распакуйте целиком. "
            f"Сохраните папки userdata и instances.\n\n{signing} "
            f"[Политика подписи]({WEB}/blob/{self.tag}/docs/CODE_SIGNING.md) · "
            f"[Исходники]({WEB}/tree/{self.commit})\n"
        )


def _assets(archive: zipfile.ZipFile, platform: str, version: str) -> dict[str, bytes]:
    names = ("deployment.json", "tuf-root.json", "release-keys.json")
    if platform != MAC:
        return {
            key: archive.read(f"{runtime_directory(version)}/launcher/assets/{key}")
            for key in names
        }
    info = plistlib.loads(archive.read("OmkalityCraft.app/Contents/Info.plist"))
    if (
        info["OmkalityCraftVersion"] != version
        or info["CFBundleShortVersionString"] != Version(version).base_version
        or info["CFBundleVersion"] != Version(version).base_version
    ):
        raise ValueError("Wrong app bundle version")
    # Read the data table without executing a downloaded binary.
    with TemporaryDirectory() as work:
        binary = Path(work) / MACOS_RUNTIME
        with (
            archive.open(f"OmkalityCraft.app/Contents/MacOS/{MACOS_RUNTIME}") as source,
            binary.open("wb") as target,
        ):
            shutil.copyfileobj(source, target)
        reader = CArchiveReader(str(binary))
        return {key: reader.extract("launcher/assets/" + key) for key in names}


def verify_one(item: Candidate, directory: Path, platform: str) -> str:
    """Validate embedded trust and configuration in addition to the complete inventory."""
    archive = directory / item.filename(platform)
    info = verify_materials(archive, item.version, platform, candidate=item.identity)
    with zipfile.ZipFile(archive) as bundle:
        if bundle.getinfo(bundle_entrypoint(platform)).file_size == 0:
            raise ValueError("Empty launcher entrypoint")
        assets = _assets(bundle, platform, item.version)
        item.policy.check_root(assets["tuf-root.json"])
        if assets["release-keys.json"] != TRUST.read_bytes() or json.loads(
            assets["deployment.json"]
        ) != item.policy.deployment(platform):
            raise ValueError("Wrong trust or test deployment in launcher")
    return info["sha256"]


def verify_set(
    item: Candidate, directory: Path, *, aliases: bool = True
) -> dict[str, str]:
    """Accept only the three matching triples or the complete twelve release assets."""
    expected = set()
    digests = {}
    for platform in PLATFORMS:
        name = item.filename(platform)
        expected.update(
            {name, name + ".sha256", name.removesuffix(".zip") + ".release.json"}
        )
        digest = verify_one(item, directory, platform)
        if aliases:
            alias = f"OmkalityCraft-{platform}.zip"
            expected.add(alias)
            if sha256_file(directory / alias) != digest:
                raise ValueError(f"{alias} differs from the versioned ZIP")
        digests[platform] = digest
    if {p.name for p in directory.iterdir()} != expected or any(
        p.is_symlink() or not p.is_file() for p in directory.iterdir()
    ):
        raise ValueError("Unexpected release asset set")
    return digests

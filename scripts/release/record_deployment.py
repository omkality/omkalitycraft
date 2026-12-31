"""Record verified OmkalityCraft rollouts in GitHub Deployments."""

import argparse
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from tuf.api import exceptions as tuf_errors
from tuf.ngclient import Updater
from tuf.ngclient.config import UpdaterConfig

from launcher.paths import bundle_entrypoint
from scripts.release.check_backup_deployment import verify_proof

REPOSITORY = "omkality/omkalitycraft"
API = f"https://api.github.com/repos/{REPOSITORY}"
WEB = f"https://github.com/{REPOSITORY}"
PLATFORMS = ("windows-x64", "linux-x64", "macos-arm64")
BACKUP_COMPONENTS = frozenset(
    {"profile-backups", "hourly-backups", "dj2-backup", "recovery-console"}
)


def validated(value: str, pattern: str, label: str) -> str:
    if not re.fullmatch(pattern, value):
        raise argparse.ArgumentTypeError(f"Некорректное значение {label}.")
    return value


def sha256(value: str) -> str:
    return validated(value, r"[a-f0-9]{64}", "SHA-256")


def revision(value: str) -> str:
    return validated(value, r"[a-f0-9]{40}", "Git SHA")


def identifier(value: str) -> str:
    return validated(value, r"[a-z0-9][a-z0-9-]{0,31}", "компонента")


def version(value: str) -> str:
    return validated(value, r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}", "версии")


def api_origin(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
    ):
        raise argparse.ArgumentTypeError("Укажите HTTPS-адрес публичного API.")
    return value.rstrip("/")


def github_token() -> str:
    if token := os.environ.get("GH_TOKEN"):
        return token
    credentials = subprocess.run(
        ["git", "-c", "credential.interactive=never", "credential", "fill"],
        input=f"protocol=https\nhost=github.com\npath={REPOSITORY}.git\n\n",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if credentials.returncode != 0:
        raise ValueError("Нужен GH_TOKEN или настроенный Git credential helper.")
    for line in credentials.stdout.splitlines():
        if line.startswith("password="):
            return line.removeprefix("password=")
    raise ValueError("Git credential helper не вернул токен GitHub.")


class GitHub:
    """Make authenticated requests to the project's repository."""

    def __init__(self, token: str):
        self.token = token

    def request(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        request = Request(
            f"{API}/{path}",
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "OmkalityCraft-deployments",
                "X-GitHub-Api-Version": "2026-03-10",
            },
            method=method,
        )
        if self.token:
            request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        elif method != "GET":
            raise ValueError("Read-only GitHub client")
        with urlopen(request, timeout=20) as response:
            return json.load(response)


@dataclass(frozen=True)
class Deployment:
    """Identify a verified release and the immutable files it installed."""

    environment: str
    revision: str
    component: str
    version: str
    digests: dict[str, str]
    url: str = ""

    @property
    def task(self) -> str:
        return f"deploy:{self.component}"

    @property
    def payload(self) -> dict[str, Any]:
        return {"version": self.version, "sha256": self.digests}


def check_zip(origin: str, platform: str, digest: str, size: int) -> None:
    request = Request(
        f"{origin}/updates/targets/{platform}/{digest}.launcher.zip",
        headers={"Range": "bytes=0-3", "Accept-Encoding": "identity"},
    )
    with urlopen(request, timeout=15) as response:
        if (
            response.status != 206
            or response.headers.get("Content-Range") != f"bytes 0-3/{size}"
            or response.read(4) != b"PK\x03\x04"
        ):
            raise ValueError(f"{platform}: публичный ZIP не соответствует цели TUF.")


def verify_launcher(
    github: GitHub, origin: str, trust_root: Path, release_version: str
) -> Deployment:
    """Match the active signed targets with the three published platform ZIPs."""
    tag = f"launcher-v{release_version}"
    release = github.request("GET", f"releases/tags/{tag}")
    if release["draft"] or release["prerelease"]:
        raise ValueError("Стабильный релиз лаунчера ещё не опубликован.")
    assets = {asset["name"]: asset for asset in release["assets"]}
    digests = {}
    with TemporaryDirectory(prefix="omk-deployment-tuf-") as directory:
        updater = Updater(
            directory,
            f"{origin}/updates/metadata/",
            config=UpdaterConfig(max_root_rotations=32),
            bootstrap=trust_root.read_bytes(),
        )
        updater.refresh()
        for platform in PLATFORMS:
            target = updater.get_targetinfo(f"{platform}/launcher.zip")
            if (
                target is None
                or target.custom["version"] != release_version
                or target.custom["entrypoint"] != bundle_entrypoint(platform)
            ):
                raise ValueError(f"{platform}: на канале TUF активна другая версия.")
            digest = sha256(target.hashes["sha256"])
            for name in (
                f"OmkalityCraft-{release_version}-{platform}.zip",
                f"OmkalityCraft-{platform}.zip",
            ):
                asset = assets.get(name, {})
                if (
                    asset.get("state") != "uploaded"
                    or asset.get("size") != target.length
                    or asset.get("digest") != f"sha256:{digest}"
                ):
                    raise ValueError(
                        f"{name}: GitHub и TUF указывают на разные архивы."
                    )
            check_zip(origin, platform, digest, target.length)
            digests[platform] = digest
    commit = github.request("GET", f"commits/{tag}")
    return Deployment(
        "launcher-stable",
        revision(commit["sha"]),
        "launcher",
        release_version,
        digests,
        f"{WEB}/releases/tag/{tag}",
    )


def _require_commit(github: GitHub, commit: str) -> None:
    if github.request("GET", f"commits/{commit}")["sha"] != commit:
        raise ValueError("SHA исходников отсутствует в репозитории.")


def verify_backups(github: GitHub, commit: str, proof: Path) -> Deployment:
    """Verify every included backup profile before recording the shared release."""
    installed, digests = verify_proof(commit, proof)
    _require_commit(github, installed)
    if commit != installed:
        _require_commit(github, commit)
    return Deployment("vps-prod", installed, "profile-backups", installed[:12], digests)


def verify_vps(
    github: GitHub,
    commit: str,
    component: str,
    release_version: str,
    digest: str,
    evidence: Path,
) -> Deployment:
    """Accept the installed hash produced by the operator's successful VPS check."""
    if component in BACKUP_COMPONENTS:
        raise ValueError("Для служб резервных копий используйте команду backups.")
    proof = evidence.read_text(encoding="utf-8").strip().splitlines()
    if len(proof) != 1 or proof[0].split(maxsplit=1)[0] != digest:
        raise ValueError("SHA-256 рабочего артефакта отличается от проверенной сборки.")
    _require_commit(github, commit)
    return Deployment(
        "vps-prod", commit, component, release_version, {component: digest}
    )


def record(github: GitHub, deployment: Deployment) -> int:
    """Create or finish the record without duplicating a verified rollout on retry."""
    query = urlencode(
        {
            "environment": deployment.environment,
            "sha": deployment.revision,
            "task": deployment.task,
            "per_page": 100,
        }
    )
    for previous in github.request("GET", f"deployments?{query}"):
        data = previous["payload"]
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                continue
        if data == deployment.payload:
            deployment_id = previous["id"]
            statuses = github.request(
                "GET", f"deployments/{deployment_id}/statuses?per_page=1"
            )
            if statuses and statuses[0]["state"] == "success":
                return deployment_id
            break
    else:
        try:
            github.request("GET", f"environments/{deployment.environment}")
        except HTTPError as error:
            if error.code != 404:
                raise
            github.request("PUT", f"environments/{deployment.environment}", {})
        response = github.request(
            "POST",
            "deployments",
            {
                "ref": deployment.revision,
                "task": deployment.task,
                "environment": deployment.environment,
                "description": f"{deployment.component} {deployment.version}",
                "payload": deployment.payload,
                "production_environment": True,
                "auto_merge": False,
                "required_contexts": [],
            },
        )
        if response["sha"] != deployment.revision:
            raise ValueError("GitHub вернул другую ревизию выкладки.")
        deployment_id = response["id"]

    github.request(
        "POST",
        f"deployments/{deployment_id}/statuses",
        {
            "state": "success",
            "description": f"Проверена выкладка {deployment.component} {deployment.version}",
            "environment_url": deployment.url,
            "auto_inactive": False,
        },
    )
    return deployment_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="target", required=True)
    launcher = modes.add_parser("launcher")
    launcher.add_argument("--origin", required=True, type=api_origin)
    launcher.add_argument("--trust-root", required=True, type=Path)
    launcher.add_argument("--version", required=True, type=version)
    backups = modes.add_parser("backups")
    backups.add_argument(
        "--revision",
        required=True,
        type=revision,
        help="Полный SHA эталонного коммита. В Deployments записывается коммит из отчёта VPS.",
    )
    backups.add_argument("--proof", required=True, type=Path)
    vps = modes.add_parser("vps")
    vps.add_argument("--revision", required=True, type=revision)
    vps.add_argument("--component", required=True, type=identifier)
    vps.add_argument("--version", required=True, type=version)
    vps.add_argument("--sha256", required=True, type=sha256)
    vps.add_argument("--verified-digest", required=True, type=Path)
    args = parser.parse_args()
    try:
        github = GitHub(github_token())
        if args.target == "launcher":
            deployment = verify_launcher(
                github, args.origin, args.trust_root, args.version
            )
        elif args.target == "backups":
            deployment = verify_backups(github, args.revision, args.proof)
        else:
            deployment = verify_vps(
                github,
                args.revision,
                args.component,
                args.version,
                args.sha256,
                args.verified_digest,
            )
        deployment_id = record(github, deployment)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        tuf_errors.RepositoryError,
        tuf_errors.DownloadError,
        argparse.ArgumentTypeError,
        subprocess.TimeoutExpired,
    ) as error:
        parser.exit(1, f"Запись выкладки не подтверждена. {error}\n")
    print(f"{deployment.environment} #{deployment_id} {deployment.revision}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

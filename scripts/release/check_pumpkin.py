"""Prepare pinned metadata for a numbered upstream Pumpkin release."""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from omk.shared.profiles import PROJECT_ROOT

REPOSITORY = "https://api.github.com/repos/Pumpkin-MC/Pumpkin"
TAG = re.compile(
    r"(\d{1,5})\.(\d{1,5})\.(\d{1,5})\+(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)-(\d{1,5}\.\d{1,5}(?:\.\d{1,5})?)",
    re.ASCII,
)
SHA256 = re.compile(r"[a-f0-9]{64}")
COMMIT = re.compile(r"[a-f0-9]{40}")
ASSETS = ("pumpkin-X64-Linux", "pumpkin-X64-Windows.exe")
LOCK = PROJECT_ROOT / "deploy/game/pumpkin/upstream.json"


def version(tag: str) -> tuple[tuple[int, ...], ...]:
    """Compare the server, Java and Bedrock versions numerically."""
    match = TAG.fullmatch(tag)
    if match is None:
        raise ValueError(f"Unrecognized numbered Pumpkin tag: {tag[:50]!r}")
    major, minor, patch, java, bedrock = match.groups()
    return (
        (int(major), int(minor), int(patch)),
        tuple(map(int, java.split("."))),
        tuple(map(int, bedrock.split("."))),
    )


def _read_api(path: str) -> dict:
    request = Request(
        REPOSITORY + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "OmkalityCraft",
        },
    )
    with urlopen(request, timeout=20) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Oversized Pumpkin API response")
    return json.loads(raw)


def candidate(release: dict, revision: str) -> dict:
    """Validate metadata for the candidate without executing or trusting its binary."""
    tag = release["tag_name"]
    if release["draft"] is not False or release["prerelease"] is not False:
        raise ValueError("Expected a published numbered Pumpkin release")
    version(tag)
    if not COMMIT.fullmatch(revision):
        raise ValueError("Missing Pumpkin commit revision")
    assets = {}
    for name in ASSETS:
        matching = [item for item in release["assets"] if item["name"] == name]
        if len(matching) != 1:
            raise ValueError(f"Missing unique Pumpkin release asset {name}")
        digest = matching[0].get("digest")
        if (
            not isinstance(digest, str)
            or not digest.startswith("sha256:")
            or not SHA256.fullmatch(digest[7:])
        ):
            raise ValueError(f"Missing SHA-256 for Pumpkin asset {name}")
        assets[name] = digest[7:]
    return {
        "tag": tag,
        "revision": revision,
        "java": tag.split("+", 1)[1].split("-", 1)[0],
        "assets": assets,
    }


def main() -> None:
    """Compare upstream with the lock and write candidate metadata on a new release."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", required=True, type=Path)
    args = parser.parse_args()
    deployed = json.loads(LOCK.read_bytes())
    release = _read_api("/releases/latest")
    tag = release["tag_name"]
    order = version(tag)
    if order < version(deployed["tag"]):
        print(f"Закреплённая версия {deployed['tag']} новее предлагаемой версии {tag}.")
        return
    revision = _read_api(f"/commits/{quote(tag, safe='')}")["sha"]
    pending = candidate(release, revision)
    if order == version(deployed["tag"]):
        if pending != deployed:
            raise ValueError("Pumpkin release changed behind the pinned version")
        print(f"Pumpkin {tag} уже закреплён. Коммит и SHA-256 совпадают.")
        return
    args.candidate.write_text(json.dumps(pending, indent=2) + "\n", encoding="utf-8")
    print(f"Доступно обновление Pumpkin с {deployed['tag']} до {tag}.")
    print(f"https://github.com/Pumpkin-MC/Pumpkin/releases/tag/{quote(tag, safe='')}")
    if pending["java"] != deployed["java"]:
        print(f"Для Minecraft Java {pending['java']} нужен новый клиентский манифест.")


if __name__ == "__main__":
    main()

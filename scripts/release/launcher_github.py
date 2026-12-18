"""GitHub release operations. Draft preparation never publishes a player release."""

import hashlib
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from launcher.releases import sha256_file
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.candidate import Candidate, verify_set
from scripts.release.record_deployment import API, PLATFORMS, REPOSITORY, GitHub
from scripts.release.stage_macos import _new_output


def verify_ref(git: GitHub, item: Candidate) -> None:
    """Resolve the annotated tag and recheck the branch immediately before a write."""
    ref = git.request("GET", f"git/ref/tags/{item.tag}")["object"]
    if ref["type"] != "tag":
        raise ValueError("An annotated launcher tag is required")
    tag = git.request("GET", f"git/tags/{ref['sha']}")
    if (
        tag["tag"] != item.tag
        or tag["object"]["type"] != "commit"
        or tag["object"]["sha"] != item.commit
    ):
        raise ValueError("Tag does not identify this checkout")
    branch = "dev" if item.preview else "master"
    if git.request("GET", f"git/ref/heads/{branch}")["object"]["sha"] != item.commit:
        raise ValueError(f"Stale candidate. Expected current {branch}")


def _description(item: Candidate) -> dict:
    # GitHub ignores target_commitish for an existing tag and may report a
    # default branch there. The annotated Git object is verified separately.
    return {
        "tag_name": item.tag,
        "name": f"OmkalityCraft {item.version}",
        "body": item.notes((PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")),
        "prerelease": item.preview,
    }


def find_release(git: GitHub, item: Candidate) -> dict | None:
    """Include private drafts. Never amend an unrelated or ambiguous release."""
    found = []
    page = 1
    while True:
        batch = git.request("GET", f"releases?per_page=100&page={page}")
        found.extend(r for r in batch if r["tag_name"] == item.tag)
        if len(batch) < 100:
            break
        page += 1
    if not found:
        return None
    release = found[0]
    if len(found) != 1 or any(
        release[k] != v for k, v in _description(item).items() if k != "body"
    ):
        raise ValueError("Conflicting GitHub release")
    if (
        release["body"].replace("\r\n", "\n").strip()
        != _description(item)["body"].strip()
    ):
        raise ValueError("Review modified release notes")
    return release


def _check_assets(release: dict, files: Path, *, partial: bool = False) -> set[str]:
    remaining = {p.name for p in files.iterdir()}
    for asset in release["assets"]:
        name = asset["name"]
        if (
            name not in remaining
            or asset["state"] != "uploaded"
            or asset["size"] != (files / name).stat().st_size
            or asset["digest"] != "sha256:" + sha256_file(files / name)
        ):
            raise ValueError("Conflicting, incomplete or unexpected GitHub asset")
        remaining.remove(name)
    if not partial and remaining:
        raise ValueError("Incomplete GitHub release")
    return remaining


def checked_release(git: GitHub, item: Candidate, files: Path) -> dict:
    """Verify the current ref and the remote byte digests against the verified local set."""
    release = find_release(git, item)
    if release is None:
        raise ValueError("Missing draft")
    _check_assets(release, files)
    verify_ref(git, item)
    return release


def _upload(git: GitHub, release_id: int, path: Path) -> None:
    url = f"https://uploads.github.com/repos/{REPOSITORY}/releases/{int(release_id)}/assets?name={quote(path.name)}"
    with path.open("rb") as source:
        request = Request(
            url,
            data=source,
            method="POST",
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(path.stat().st_size),
            },
        )
        request.add_unredirected_header("Authorization", f"Bearer {git.token}")
        with urlopen(request, timeout=300) as response:
            if json.load(response)["digest"] != "sha256:" + sha256_file(path):
                raise ValueError("Uploaded bytes differ")


def draft(git: GitHub, item: Candidate, files: Path) -> int:
    """Resume matching drafts only. Never clobber, publish, or move Latest."""
    verify_set(item, files)
    verify_ref(git, item)
    release = find_release(git, item)
    if release is None:
        release = git.request(
            "POST",
            "releases",
            {**_description(item), "draft": True, "make_latest": "false"},
        )
    if not release["draft"]:
        raise ValueError("Release is already public")
    for name in sorted(_check_assets(release, files, partial=True)):
        latest = git.request("GET", f"releases/{release['id']}")
        if not latest["draft"] or latest["tag_name"] != item.tag:
            raise ValueError("Draft changed during upload")
        _upload(git, release["id"], files / name)
    if not checked_release(git, item, files)["draft"]:
        raise ValueError("Release published during upload")
    return release["id"]


def fetch_assets(git: GitHub, item: Candidate, output: Path) -> None:
    """Fetch the nine unique files into a fresh directory, rebuild and verify aliases."""
    verify_ref(git, item)
    release = find_release(git, item)
    if release is None:
        raise ValueError("Expected a complete GitHub release")
    assets = {a["name"]: a for a in release["assets"]}
    with _new_output(output) as work:
        for platform in PLATFORMS:
            archive = item.filename(platform)
            for name in (
                archive,
                archive + ".sha256",
                archive.removesuffix(".zip") + ".release.json",
            ):
                asset = assets[name]
                request = Request(
                    f"{API}/releases/assets/{int(asset['id'])}",
                    headers={"Accept": "application/octet-stream"},
                )
                request.add_unredirected_header("Authorization", f"Bearer {git.token}")
                with (
                    urlopen(request, timeout=120) as source,
                    (work / name).open("xb") as target,
                ):
                    digest = hashlib.sha256()
                    while block := source.read(1024 * 1024):
                        digest.update(block)
                        target.write(block)
                        if target.tell() > asset["size"]:
                            raise ValueError("Oversized asset")
                    if "sha256:" + digest.hexdigest() != asset["digest"]:
                        raise ValueError("Download differs from GitHub digest")
        assemble(item, work)
        _check_assets(release, work)


def assemble(item: Candidate, files: Path) -> None:
    """Build the compatibility links only after validating every input."""
    verify_set(item, files, aliases=False)
    for platform in PLATFORMS:
        alias = files / f"OmkalityCraft-{platform}.zip"
        alias.hardlink_to(files / item.filename(platform))
    verify_set(item, files)

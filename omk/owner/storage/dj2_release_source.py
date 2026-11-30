"""Compare the owned DJ2 server components with pins in a trusted local Git commit."""

import hashlib
import json
import os
import re
from pathlib import Path

from omk.backups.offsite_process import OffsiteError, bounded
from omk.shared.fs import resolved

_MOD_ROOT = "mods/forge-1.12.2"
_PROFILE = "config/omkalitycore-profile.properties"
_JARS = {
    "core": re.compile(r"mods/(?:1\.12\.2/)?(?i:omkalitycore)(?:-[^/]+)?\.jar"),
    "dj2fix": re.compile(
        r"mods/(?:1\.12\.2/)?(?i:omkality(?:dj2fix|packfix))(?:-[^/]+)?\.jar"
    ),
}
_NAMES = {"core": "OmkalityCore", "dj2fix": "DJ2Fix"}


def _git(repository: Path, *args: str) -> bytes:
    # Read local objects only, including when a checkout is a partial clone.
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment.update(
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_LAZY_FETCH="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
    )
    try:
        return bounded(
            ["git", "--no-replace-objects", "cat-file", *args],
            environment=environment,
            directory=repository,
            timeout=5,
            maximum=32768,
        )
    except OffsiteError:
        raise OffsiteError(
            "Could not read the selected Git commit or its DJ2 release files"
        ) from None


def _paths(inventory: dict) -> dict[str, str]:
    paths = {}
    for key, pattern in _JARS.items():
        candidates = [name for name in inventory if pattern.fullmatch(name)]
        if len(candidates) != 1:
            raise OffsiteError(f"DJ2 runtime requires exactly one {_NAMES[key]} JAR")
        paths[key] = candidates[0]
    if _PROFILE not in inventory:
        raise OffsiteError("DJ2 runtime is missing its server profile")
    return paths


def verify(repository: Path, commit: str, inventory: dict) -> dict[str, str]:
    """Return the checked runtime paths and digests for an exact Git commit."""
    if (
        not isinstance(repository, Path)
        or resolved(repository) != repository
        or not (repository / ".git").exists()
        or not isinstance(commit, str)
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
    ):
        raise OffsiteError(
            "DJ2 release verification requires a local Git checkout and full commit"
        )
    if _git(repository, "-t", commit).strip() != b"commit":
        raise OffsiteError("Selected DJ2 Git object is not a commit")
    pins = _git(repository, "blob", f"{commit}:{_MOD_ROOT}/versions.json")
    profile = _git(
        repository, "blob", f"{commit}:{_MOD_ROOT}/packs/dj2/profile.properties"
    )
    try:
        manifest = json.loads(pins)
        if type(manifest["schema"]) is not int or manifest["schema"] != 1:
            raise ValueError
        digests = {key: manifest["artifacts"][key]["sha256"] for key in _JARS}
        if any(not re.fullmatch(r"[0-9a-f]{64}", value) for value in digests.values()):
            raise ValueError
    except KeyError, TypeError, ValueError:
        raise OffsiteError(
            "Invalid server artifact pins at the selected Git commit"
        ) from None

    paths = _paths(inventory)
    recorded = {name: inventory[name]["sha256"] for name in (*paths.values(), _PROFILE)}
    for key, name in paths.items():
        if recorded[name] != digests[key]:
            raise OffsiteError(f"{_NAMES[key]} differs from the selected Git commit")
    lf_profile = profile.replace(b"\r\n", b"\n")
    if recorded[_PROFILE] not in {
        hashlib.sha256(data).hexdigest()
        for data in (lf_profile, lf_profile.replace(b"\n", b"\r\n"))
    }:
        raise OffsiteError("DJ2 server profile differs from the selected Git commit")
    return recorded


def recheck(record: dict, inventory: dict) -> dict[str, str]:
    """Match saved source evidence against the verified archive during return."""
    paths = _paths(inventory)
    actual = {name: inventory[name]["sha256"] for name in (*paths.values(), _PROFILE)}
    if actual != record:
        raise OffsiteError("DJ2 runtime differs from the saved source verification")
    return actual

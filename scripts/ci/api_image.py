"""Choose an API image from tested master history. Publishing requires --publish."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.ci.api_registry import Image, Registry

IMAGE = "ghcr.io/omkality/omkalitycraft-api"
SOURCE = "https://github.com/omkality/omkalitycraft"
DOCKERFILE = "deploy/api/Dockerfile"
IGNORE = DOCKERFILE + ".dockerignore"
WORKFLOW = ".github/workflows/publish-api-image.yml"
BUILD_FLAGS = ("--platform", "linux/amd64", "--provenance=false", "--file", DOCKERFILE)

# The original single-platform publisher predates the inputs label. Only this
# reviewed recipe can inherit the equivalent build settings for old images.
LEGACY_WORKFLOW_BLOB = "91f4e2d65474a4a3f546dd5aaf99a6c982d76970"
LEGACY_FLAGS = ("--platform", "linux/amd64", "--provenance=false", "--file", DOCKERFILE)
TAG = re.compile(r"sha-([0-9a-f]{40})(?:-rebuild-([0-9]+)-([0-9]+))?")


def _git(*args: str) -> str:
    return subprocess.check_output(["git", *args], timeout=30).decode("utf-8")


def _allowlist(revision: str) -> tuple[set[str], bool]:
    """Fail closed if the Docker filter starts using other pattern semantics."""
    rules = [
        line.strip()
        for line in _git("show", f"{revision}:{IGNORE}").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    if not rules or rules[0] != "**":
        raise ValueError("API context must start with **")
    paths = {IGNORE, DOCKERFILE}
    api = False
    for rule in rules[1:]:
        if rule == "!api/**/*.py":
            api = True
        elif re.fullmatch(r"![\w.-]+(?:/[\w.-]+)*", rule) and not set(
            rule[1:].split("/")
        ) & {".", ".."}:
            paths.add(rule[1:])
        else:
            raise ValueError(f"Unsupported API context pattern: {rule}")
    return paths, api


def fingerprint(revision: str) -> str:
    """Hash the build flags and Git modes, blob IDs and names in Docker's allowlist."""
    paths, api = _allowlist(revision)
    digest = hashlib.sha256(json.dumps(BUILD_FLAGS).encode())
    missing = paths.copy()
    for entry in _git("ls-tree", "-rtz", revision).split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        if name in paths or (api and name.startswith("api/") and name.endswith(".py")):
            if not metadata.startswith(("100644 blob ", "100755 blob ")):
                raise ValueError(f"Unsupported API context entry: {name}")
            missing.discard(name)
            digest.update(b"\0" + entry.encode())
    if missing:
        raise ValueError(f"Missing API context files: {sorted(missing)}")
    return digest.hexdigest()


def _candidates(tags: set[str], history: list[str]):
    by_revision = {}
    for tag in tags:
        if match := TAG.fullmatch(tag):
            sha, run, attempt = match.groups(default="0")
            by_revision.setdefault(sha, []).append((int(run), int(attempt), tag))
    for sha in history:
        for _, _, tag in sorted(by_revision.get(sha, []), reverse=True):
            yield sha, tag


def legacy_producer(revision: str) -> bool:
    """Only the reviewed publisher predating the input label can omit it."""
    return (
        BUILD_FLAGS == LEGACY_FLAGS
        and _git("rev-parse", f"{revision}:{WORKFLOW}").strip() == LEGACY_WORKFLOW_BLOB
    )


def select(
    registry: Registry, revision: str, inputs: str, history: list[str]
) -> tuple[str, Image | None]:
    """Prefer the most recent matching master build, including after a revert."""
    tags = registry.tags()
    if os.getenv("FORCE_REBUILD") == "true":
        tag = f"sha-{revision}-rebuild-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
        if not TAG.fullmatch(tag) or tag in tags:
            raise ValueError("Invalid or occupied API rebuild tag")
        return tag, None

    for sha, tag in _candidates(tags, history):
        if sha != revision and fingerprint(sha) != inputs:
            continue
        image = registry.inspect(tag)
        if image is None:
            continue
        if image.revision != sha:
            raise ValueError("API revision label does not match tag")
        if image.inputs == inputs:
            return tag, image
        if image.inputs is None and legacy_producer(sha):
            return tag, image
        if sha == revision:
            raise ValueError("Existing API image has unexpected build inputs")
    return f"sha-{revision}", None


def publish(registry: Registry, tag: str, revision: str, inputs: str) -> Image:
    """Push a new tag and verify the exact BuildKit digest in the registry."""
    if registry.inspect(tag) is not None:
        raise ValueError("Refusing to overwrite an existing API image")
    with tempfile.TemporaryDirectory() as directory:
        metadata = Path(directory) / "build.json"
        subprocess.run(
            [
                "docker",
                "buildx",
                "build",
                *BUILD_FLAGS,
                *(["--no-cache"] if "-rebuild-" in tag else []),
                "--label",
                f"org.opencontainers.image.source={SOURCE}",
                "--label",
                f"org.opencontainers.image.revision={revision}",
                "--label",
                f"io.omkalitycraft.api.inputs.sha256={inputs}",
                "--tag",
                f"{IMAGE}:{tag}",
                "--metadata-file",
                str(metadata),
                "--push",
                ".",
            ],
            check=True,
        )
        digest = json.loads(metadata.read_text(encoding="utf-8"))[
            "containerimage.digest"
        ]
    image = registry.inspect(tag)
    if image != Image(digest, revision, inputs):
        raise ValueError("Published API image verification failed")
    return image


def main() -> None:
    """Report the choice and let Actions skip registry login on reuse."""
    revision = os.environ["REVISION"]
    if (
        not re.fullmatch("[0-9a-f]{40}", revision)
        or _git("rev-parse", "HEAD").strip() != revision
    ):
        raise ValueError("Expected the tested API revision at HEAD")
    # A newer push can finish CI first and already have published these inputs.
    history = _git("rev-list", "--first-parent", "origin/master").splitlines()
    if revision not in history:
        raise ValueError("Tested revision is outside the master first-parent history")
    registry = Registry()
    inputs = fingerprint(revision)
    tag, image = select(registry, revision, inputs, history)
    if image:
        action = "Reused"
    elif sys.argv[1:] == ["--publish"]:
        image = publish(registry, tag, revision, inputs)
        action = "Published"
    else:
        print(f"Build needed for {tag} (inputs {inputs})")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("build=true", file=output)
        return
    summary = (
        f"### {action} API image\n\n"
        f"- Tested master: `{revision}`\n"
        f"- Image source: `{image.revision}`\n"
        f"- Inputs: `sha256:{inputs}`\n"
        f"- Tag: `{tag}`\n"
        f"- Image: `{IMAGE}@{image.digest}`"
    )
    print(summary)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
        print(summary, file=output)


if __name__ == "__main__":
    main()

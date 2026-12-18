"""Choose CI suites from local Git history, or require everything on uncertainty."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

JOBS = frozenset(
    {
        "python",
        "windows",
        "desktop",
        "portable",
        "owner_tui",
        "forge_mods",
        "drasl",
        "api_integration",
        "operations",
    }
)
FULL = JOBS | {"stress", "api_smoke"}
API = {"api_integration", "api_smoke", "drasl"}
GUI = {"desktop", "drasl"}
# Apply *all* matching rules. New top-level or shared paths default to full CI.
RULES = (
    (("api/", "tests/integration/", "tests/unit/api/", "deploy/api/"), API),
    (
        ("omk/accounts/", "tests/unit/accounts/", "deploy/auth", "deploy/drasl/"),
        API | GUI | {"stress", "portable"},
    ),
    (
        ("omk/owner/", "tests/unit/owner/", "deploy/owner/"),
        {"drasl", "operations", "owner_tui"},
    ),
    (
        ("omk/backups/", "deploy/metrics/"),
        {"operations", "drasl", "owner_tui"},
    ),
    (
        (
            "tui/",
            "scripts/check_owner_tui.py",
            "scripts/macos_owner_tui.py",
            "scripts/tui_",
            "deploy/tui-lab/",
        ),
        {"owner_tui"},
    ),
    (
        ("mods/", "scripts/check_mod_sources.py", "scripts/check_forge_mods.py"),
        {"forge_mods"},
    ),
    (("launcher/", "tests/ui/", "tests/unit/launcher/"), GUI),
    (
        (
            "launcher/ui/",
            "launcher/__main__",
            "launcher/activation",
            "launcher/branding",
            "launcher/discord_presence",
            "launcher/server_status",
            "launcher/widgets",
            "launcher/controller",
            "launcher/dashboard",
            "launcher/tasks",
            "launcher/skin",
            "launcher/app",
            "tests/ui/",
        ),
        {"stress"},
    ),
    (
        (
            "launcher/update",
            "launcher/activation",
            "launcher/__",
            "launcher/version",
            "launcher/assets/",
            "launcher/install",
            "launcher/pack/",
            "launcher/paths",
            "launcher/files",
            "launcher/releases",
            "launcher/storage",
            "launcher/app",
            "launcher/download",
            "tests/unit/launcher/test_portable",
            "tests/unit/launcher/test_launcher_update",
            "tests/unit/launcher/test_tuf",
            "tests/unit/launcher/test_smoke",
            "tests/unit/launcher/test_packaging",
            "scripts/release/",
            "scripts/build_launcher.py",
            "scripts/smoke_bundle.py",
            "scripts/release_materials.py",
            "tests/unit/release/",
        ),
        GUI | {"stress", "portable"},
    ),
)
DOCS = {"README.md", "CHANGELOG.md", "AGENTS.md", "docs/README.md"}


def select(paths: list[str]) -> frozenset[str]:
    """Union component dependencies. Python also checks generated documentation."""
    if not paths:
        return FULL
    checks = {"python"}
    for path in paths:
        if path in DOCS or path.startswith("docs/"):
            continue
        if Path(path).name in {
            "uv.lock",
            "Cargo.lock",
            "gradle.lockfile",
            "package-lock.json",
        }:
            return FULL
        matches = [deps for prefixes, deps in RULES if path.startswith(prefixes)]
        if not matches:
            return FULL
        checks.add("windows")
        checks.update(*matches)
    return frozenset(checks)


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], timeout=45)


def _commit(value: str) -> str:
    if not re.fullmatch("[0-9a-f]{40}", value) or value == "0" * 40:
        raise ValueError("Missing or invalid event commit")
    return value


def _verified_dev_push(base: str) -> bool:
    """Only reuse a completed green push of this exact tree on the same branch."""
    repo = "omkality/omkalitycraft"
    if os.environ.get("GITHUB_REPOSITORY") != repo:
        return False
    response = subprocess.check_output(
        [
            "gh",
            "api",
            f"repos/{repo}/actions/workflows/checks.yml/runs"
            f"?event=push&branch=dev&head_sha={base}&per_page=1",
        ],
        timeout=15,
    )
    runs = json.loads(response)["workflow_runs"]
    if not isinstance(runs, list) or len(runs) != 1:
        return False
    run = runs[0]
    return (
        run["repository"]["full_name"] == run["head_repository"]["full_name"] == repo
        and run["path"] == ".github/workflows/checks.yml"
        and run["head_branch"] == "dev"
        and run["event"] == "push"
        and run["head_sha"] == base
        and run["status"] == "completed"
        and run["conclusion"] == "success"
    )


def plan(event: str, payload: dict) -> frozenset[str]:
    """Use the whole push or PR diff, without API pagination or path limits."""
    try:
        if (
            event == "push"
            and payload["ref"] == "refs/heads/dev"
            and not payload["forced"]
        ):
            base, head = _commit(payload["before"]), _commit(payload["after"])
            _git("merge-base", "--is-ancestor", base, head)
        elif (
            event == "pull_request" and payload["pull_request"]["base"]["ref"] == "dev"
        ):
            pr = payload["pull_request"]
            head = _commit(pr["head"]["sha"])
            base = _commit(
                _git("merge-base", "--all", _commit(pr["base"]["sha"]), head)
                .decode()
                .strip()
            )
        else:
            return FULL
        diff = _git("diff", "--no-renames", "--name-only", "-z", base, head, "--")
        if not diff:
            if (
                event == "push"
                and base != head
                and _git("rev-parse", base + "^{tree}")
                == _git("rev-parse", head + "^{tree}")
                and _verified_dev_push(base)
            ):
                print("Verified unchanged dev tree from", base)
                return frozenset({"python"})
            return FULL
        return select(diff.decode().removesuffix("\0").split("\0"))
    except (
        KeyError,
        TypeError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(
            f"Incomplete change history ({type(error).__name__}). Requiring all checks.",
            file=sys.stderr,
        )
        return FULL


def gate(needs: dict) -> None:
    """Never accept a failed, cancelled or unexpectedly skipped suite."""
    if needs["plan"]["result"] != "success" or set(needs) != JOBS | {"plan"}:
        raise ValueError("Invalid CI dependency list")
    checks = json.loads(needs["plan"]["outputs"]["checks"])
    if set(checks) != FULL or checks["python"] is not True:
        raise ValueError("Incomplete CI plan")
    for job in sorted(JOBS):
        expected = "success" if checks[job] else "skipped"
        if needs[job]["result"] != expected:
            raise ValueError(f"{job}: expected {expected}, got {needs[job]['result']}")


if __name__ == "__main__":
    if sys.argv[1:] == ["gate"]:
        gate(json.loads(os.environ["CHECK_RESULTS"]))
    else:
        selected = plan(
            os.environ["GITHUB_EVENT_NAME"],
            json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()),
        )
        print("Required:", *sorted(selected))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print(
                "checks=" + json.dumps({job: job in selected for job in sorted(FULL)}),
                file=output,
            )

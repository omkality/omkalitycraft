"""Verify event ranges, conservative selection and the stable required status."""

import ast
import json
import subprocess

import pytest
import yaml

from omk.shared.profiles import PROJECT_ROOT
from scripts.ci.plan import FULL, JOBS, gate, plan, select


@pytest.mark.parametrize(
    ("path", "required", "omitted"),
    [
        ("docs/src/page.mdx", {"python"}, {"windows", "drasl"}),
        (
            "api/settings/config.py",
            {"api_smoke", "api_integration", "drasl", "windows"},
            {"portable"},
        ),
        ("launcher/ui/navigation.py", {"desktop", "stress", "drasl"}, {"portable"}),
        ("launcher/updater.py", {"portable", "windows", "desktop"}, {"forge_mods"}),
        ("scripts/build_launcher.py", {"portable"}, {"forge_mods"}),
        ("mods/dj2/src/Test.java", {"forge_mods"}, {"desktop"}),
        (
            "deploy/auth-lab/compose.yaml",
            {"api_integration", "drasl", "desktop"},
            set(),
        ),
        ("tui/src/app.rs", {"owner_tui", "windows"}, {"portable", "desktop"}),
    ],
)
def test_component_suites(path, required, omitted):
    assert required <= select([path])
    assert not omitted & select([path])


@pytest.mark.parametrize(
    "path",
    [
        "omk/shared/game.py",
        "uv.lock",
        "tui/Cargo.lock",
        ".github/workflows/checks.yml",
        "new",
        "profiles/servers.toml",
    ],
)
def test_full_checks_on_unknown_or_shared_changes(path):
    assert select([path, "docs/page.md"]) == FULL


def test_git_diff_includes_both_rename_paths_deletions_and_earlier_commits(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True, timeout=15).strip()

    git("init", "--quiet")
    for folder in ("docs", "mods", "tui"):
        (tmp_path / folder).mkdir()
    source = tmp_path / "mods/Old name.java"
    source.write_text("original")
    deleted = tmp_path / "tui/settings"
    deleted.write_text("deleted")
    git("add", ".")
    for title in ("initial", "delete", "rename"):
        git(
            "-c",
            "user.name=CI",
            "-c",
            "user.email=ci@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            title,
        )
        if title == "initial":
            base = git("rev-parse", "HEAD")
            git("rm", "tui/settings")
        if title == "delete":
            git("mv", "mods/Old name.java", "docs/new name.md")
    head = git("rev-parse", "HEAD")
    push = {"ref": "refs/heads/dev", "forced": False, "before": base, "after": head}
    pr = {"pull_request": {"base": {"sha": base, "ref": "dev"}, "head": {"sha": head}}}
    assert (
        {"forge_mods", "owner_tui"}
        <= plan("push", push)
        == plan("pull_request", pr)
        < FULL
    )
    for changes in (
        {"forced": True},
        {"before": "0" * 40},
        {"before": "a" * 40},
        {"ref": "refs/heads/master"},
        {"ref": "refs/tags/launcher-v1.2.3"},
    ):
        assert plan("push", {**push, **changes}) == FULL
    pr["pull_request"]["base"]["ref"] = "master"
    assert plan("pull_request", pr) == plan("workflow_dispatch", {}) == FULL


def test_planner_runs_before_uv_on_ubuntu_24():
    ast.parse(
        (PROJECT_ROOT / "scripts/ci/plan.py").read_bytes(), feature_version=(3, 12)
    )


def test_gate_verifies_every_job_and_skips_only_by_plan():
    workflow = yaml.load(
        (PROJECT_ROOT / ".github/workflows/checks.yml").read_bytes(),
        Loader=yaml.BaseLoader,
    )
    jobs = workflow["jobs"]
    assert set(jobs["required"]["needs"]) == JOBS | {"plan"} == set(jobs) - {"required"}
    assert jobs["required"]["if"] == "always()"
    checks = {name: name in select(["tui/src/main.rs"]) for name in FULL}
    results = {job: {"result": "success" if checks[job] else "skipped"} for job in JOBS}
    results["plan"] = {"result": "success", "outputs": {"checks": json.dumps(checks)}}
    gate(results)
    for job, state in (
        ("desktop", "failure"),
        ("plan", "failure"),
        ("windows", "cancelled"),
        ("owner_tui", "skipped"),
    ):
        with pytest.raises(ValueError):
            gate({**results, job: {"result": state}})

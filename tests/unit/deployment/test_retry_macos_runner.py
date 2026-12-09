from pathlib import Path

import pytest
import yaml

from scripts.retry_macos_runner import retry_missing_runner


@pytest.mark.parametrize(
    ("subject", "override", "retry"),
    [
        pytest.param("job", {}, True, id="confirmed-runner-cancellation"),
        pytest.param("job", {"runner_id": None}, True, id="unassigned-runner"),
        pytest.param("run", {"event": "pull_request"}, False, id="pull-request"),
        pytest.param("run", {"head_branch": "dev"}, False, id="dev"),
        pytest.param(
            "run", {"head_repository": {"full_name": "fork/project"}}, False, id="fork"
        ),
        pytest.param("run", {"run_attempt": 2}, False, id="retry-limit"),
        pytest.param("check", {"name": "Owner TUI (macos-15)"}, False, id="other-job"),
        pytest.param("check", {"conclusion": "failure"}, False, id="test-failure"),
        pytest.param("check", {"details_url": "44"}, False, id="unbound-job-link"),
        pytest.param(
            "annotation", {"annotation_level": "notice"}, False, id="capacity-notice"
        ),
        pytest.param("annotation", {"message": "Cancelled"}, False, id="manual-cancel"),
        pytest.param("job", {"run_id": 45}, False, id="different-run"),
        pytest.param("job", {"runner_id": 123}, False, id="runner-assigned"),
        pytest.param(
            "job", {"steps": [{"name": "Set up job"}]}, False, id="job-started"
        ),
        pytest.param("latest", {"run_attempt": 2}, False, id="already-retried"),
        pytest.param("head", {"sha": "def"}, False, id="master-advanced"),
    ],
)
def test_retry_requires_a_macos_runner_cancellation(subject, override, retry):
    repository = "owner/project"
    job_name = "Portable startup (macos-15)"
    run = {
        "id": 41,
        "path": ".github/workflows/checks.yml",
        "event": "push",
        "head_branch": "master",
        "head_repository": {"full_name": repository},
        "head_sha": "abc",
        "check_suite_id": 42,
        "run_attempt": 1,
        "status": "completed",
        "conclusion": "failure",
    }
    check = {
        "id": 43,
        "name": job_name,
        "app": {"slug": "github-actions"},
        "conclusion": "cancelled",
        "details_url": f"https://github.com/{repository}/actions/runs/41/job/44",
    }
    annotation = {
        "annotation_level": "failure",
        "message": (
            "The job was not acquired by Runner of type hosted "
            "even after multiple attempts"
        ),
    }
    job = {
        "run_id": 41,
        "name": job_name,
        "check_run_url": f"https://api.github.com/repos/{repository}/check-runs/43",
        "status": "completed",
        "head_sha": "abc",
        "run_attempt": 1,
        "conclusion": "cancelled",
        "runner_id": 0,
        "runner_name": "",
        "steps": [],
    }
    latest = run.copy()
    head = {"sha": "abc"}
    records = {
        "run": run,
        "check": check,
        "annotation": annotation,
        "job": job,
        "latest": latest,
        "head": head,
    }
    records[subject].update(override)
    replies = {
        "check-suites/42/check-runs?check_name=Portable+startup+%28macos-15%29&filter=latest": {
            "check_runs": [check]
        },
        "check-runs/43/annotations": [annotation],
        "actions/jobs/44": job,
        "actions/runs/41": latest,
        "git/ref/heads/master": {"object": head},
    }
    mutations = []

    def api(method, endpoint):
        if method == "POST":
            mutations.append(endpoint)
            return None
        return replies[endpoint]

    event = {"action": "completed", "workflow_run": run}
    assert retry_missing_runner(event, repository, api) == (44 if retry else None)
    assert mutations == (["actions/jobs/44/rerun"] if retry else [])


def test_portable_check_has_no_dependent_jobs():
    workflow = Path(__file__).resolve().parents[3] / ".github/workflows/checks.yml"
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    for job in jobs.values():
        needs = job.get("needs", [])
        assert needs != "portable"
        assert not isinstance(needs, list) or "portable" not in needs

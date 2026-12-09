"""Recorded GitHub Actions shapes for runner cancellation and copied results."""

import pytest


class RunnerRetry:
    """Build a workflow run, expose its check history, and record retry requests."""

    repository = "owner/project"

    def __init__(self):
        self.run = {
            "id": 41,
            "path": ".github/workflows/checks.yml",
            "event": "push",
            "head_branch": "master",
            "head_repository": {"full_name": self.repository},
            "head_sha": "abc",
            "check_suite_id": 42,
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "failure",
        }
        self.latest = {}
        self.head = {"sha": "abc"}
        self.checks = []
        self.endpoints = {}
        self.mutations = []

    def check(self, name, *, attempt=1, completed_at="first", conclusion="cancelled"):
        """Add a GitHub job and its matching check result and runner annotation."""
        job_id = 100 + len(self.checks)
        check_id = job_id + 100
        check = {
            "id": check_id,
            "name": name,
            "app": {"slug": "github-actions"},
            "status": "completed",
            "conclusion": conclusion,
            "completed_at": completed_at,
            "details_url": f"https://github.com/{self.repository}/actions/runs/41/job/{job_id}",
        }
        job = {
            "id": job_id,
            "name": name,
            "head_sha": "abc",
            "run_id": 41,
            "run_attempt": attempt,
            "check_run_url": f"https://api.github.com/repos/{self.repository}/check-runs/{check_id}",
            "status": "completed",
            "conclusion": conclusion,
            "runner_id": 0,
            "runner_name": "",
            "steps": [],
        }
        annotation = {
            "annotation_level": "failure",
            "message": "The job was not acquired by Runner of type hosted even after multiple attempts",
        }
        self.checks.append(check)
        self.endpoints[f"actions/jobs/{job_id}"] = job
        self.endpoints[f"check-runs/{check_id}/annotations"] = [annotation]
        return check, job, annotation

    def api(self, method, endpoint):
        """Return synthetic API responses without touching live GitHub."""
        if method == "POST":
            self.mutations.append(endpoint)
            return None
        if endpoint == "check-suites/42/check-runs?filter=all&per_page=100":
            return {"total_count": len(self.checks), "check_runs": self.checks[::-1]}
        if endpoint == "actions/runs/41":
            return {**self.run, **self.latest}
        if endpoint == "git/ref/heads/master":
            return {"object": self.head}
        return self.endpoints[endpoint]


@pytest.fixture(name="runner_retry")
def runner_retry_fixture():
    """Track requests against an isolated workflow run."""
    return RunnerRetry()

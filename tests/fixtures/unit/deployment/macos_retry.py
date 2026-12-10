"""GitHub Actions attempt results, including delayed copies and cancellations."""

import pytest


class RunnerRetry:
    """Build a workflow run, expose its check history, and record retry requests."""

    repository = "owner/project"

    def __init__(self, branch):
        self.branch = branch
        self.run = {
            "id": 41,
            "path": ".github/workflows/checks.yml",
            "event": "push",
            "head_branch": branch,
            "head_repository": {"full_name": self.repository},
            "head_sha": "abc",
            "run_attempt": 1,
            "status": "completed",
            "conclusion": "failure",
        }
        self.latest = {}
        self.head = {"sha": "abc"}
        self.jobs = {}
        self.annotations = {}
        self.hidden_polls = {}
        self.mutations = []
        self.pauses = []

    def job(self, name, *, attempt=1, completed_at="first", conclusion="cancelled"):
        """Add a job to an attempt and give its check the runner failure annotation."""
        job_id = 100 + sum(len(results) for results in self.jobs.values())
        check_id = job_id + 100
        job = {
            "id": job_id,
            "name": name,
            "head_sha": "abc",
            "run_id": 41,
            "run_attempt": attempt,
            "check_run_url": f"https://api.github.com/repos/{self.repository}/check-runs/{check_id}",
            "status": "completed",
            "conclusion": conclusion,
            "completed_at": completed_at,
            "runner_id": 0,
            "runner_name": "",
            "steps": [],
        }
        annotation = {
            "annotation_level": "failure",
            "message": "The job was not acquired by Runner of type hosted even after multiple attempts",
        }
        endpoint = f"actions/runs/41/attempts/{attempt}/jobs?per_page=100"
        self.jobs.setdefault(endpoint, []).append(job)
        self.annotations[f"check-runs/{check_id}/annotations"] = [annotation]
        return job, annotation

    def api(self, method, endpoint):
        """Return synthetic API responses without touching live GitHub."""
        if method == "POST":
            self.mutations.append(endpoint)
            return None
        if endpoint.startswith("actions/runs/41/attempts/"):
            visible_jobs = []
            for job in self.jobs.get(endpoint, []):
                if self.hidden_polls.get(job["id"], 0):
                    self.hidden_polls[job["id"]] -= 1
                else:
                    visible_jobs.append(job)
            return {"total_count": len(visible_jobs), "jobs": visible_jobs}
        if endpoint == "actions/runs/41":
            return {**self.run, **self.latest}
        if endpoint == f"git/ref/heads/{self.branch}":
            return {"object": self.head}
        return self.annotations[endpoint]


@pytest.fixture(name="runner_retry", params=("master", "dev"))
def runner_retry_fixture(request):
    """Track requests against an isolated workflow run."""
    return RunnerRetry(request.param)

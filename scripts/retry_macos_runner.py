"""Retry the master portable macOS check once when GitHub did not start it."""

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

JOB_NAME = "Portable startup (macos-15)"
RUNNER_ERROR = "The job was not acquired by Runner of type hosted"


def retry_missing_runner(
    event: dict, repository: str, api: Callable[[str, str], Any]
) -> int | None:
    """Request a retry for an unstarted GitHub job on the current master commit."""
    run = event["workflow_run"]
    if (
        event["action"] != "completed"
        or run["path"] != ".github/workflows/checks.yml"
        or run["event"] != "push"
        or run["head_branch"] != "master"
        or (run.get("head_repository") or {}).get("full_name") != repository
        or run["conclusion"] != "failure"
        or run["run_attempt"] != 1
    ):
        return None

    run_id = run["id"]
    query = urlencode({"check_name": JOB_NAME, "filter": "latest"})
    suite = api("GET", f"check-suites/{run['check_suite_id']}/check-runs?{query}")
    checks = suite["check_runs"]
    if len(checks) != 1:
        return None

    check = checks[0]
    if (
        check["name"] != JOB_NAME
        or check["app"]["slug"] != "github-actions"
        or check["conclusion"] != "cancelled"
    ):
        return None

    annotations = api("GET", f"check-runs/{check['id']}/annotations")
    if not any(
        item["annotation_level"] == "failure"
        and item["message"].startswith(RUNNER_ERROR)
        for item in annotations
    ):
        return None

    job_link = f"https://github.com/{repository}/actions/runs/{run_id}/job/"
    details_url = check["details_url"]
    job_number = details_url.removeprefix(job_link)
    if not details_url.startswith(job_link) or not job_number.isdecimal():
        return None

    job_id = int(job_number)
    job = api("GET", f"actions/jobs/{job_id}")
    if (
        job["run_id"] != run_id
        or job["run_attempt"] != 1
        or job["head_sha"] != run["head_sha"]
        or job["name"] != JOB_NAME
        or job["check_run_url"].rsplit("/", 1)[-1] != str(check["id"])
        or job["status"] != "completed"
        or job["conclusion"] != "cancelled"
        or job["runner_id"]
        or job["runner_name"]
        or job["steps"]
    ):
        return None

    latest = api("GET", f"actions/runs/{run_id}")
    if (
        latest["run_attempt"] != 1
        or latest["status"] != "completed"
        or latest["conclusion"] != "failure"
        or api("GET", "git/ref/heads/master")["object"]["sha"] != run["head_sha"]
    ):
        return None

    api("POST", f"actions/jobs/{job_id}/rerun")
    return job_id


def main() -> None:
    """Read the GitHub event and call the repository API with the job token."""
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    repository = os.environ["GITHUB_REPOSITORY"]

    def api(method, endpoint):
        result = subprocess.check_output(
            ["gh", "api", "--method", method, f"repos/{repository}/{endpoint}"],
            encoding="utf-8",
            timeout=30,
        )
        return json.loads(result) if result.strip() else None

    job_id = retry_missing_runner(event, repository, api)
    if job_id is None:
        print("No eligible macOS startup retry")
    else:
        print(f"Requested a retry for macOS startup job {job_id}")


if __name__ == "__main__":
    main()

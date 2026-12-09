"""Retry the macOS owner and startup checks if GitHub could not start them."""

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

JOB_NAMES = ("Portable startup (macos-15)", "Owner TUI (macos-15)")
RUNNER_ERROR = "The job was not acquired by Runner of type hosted"


def _unstarted_job(check, run, repository, api):
    if (
        check["app"]["slug"] != "github-actions"
        or check["status"] != "completed"
        or check["conclusion"] != "cancelled"
    ):
        return None

    job_link = f"https://github.com/{repository}/actions/runs/{run['id']}/job/"
    details_url = check["details_url"]
    job_number = details_url.removeprefix(job_link)
    if not details_url.startswith(job_link) or not job_number.isdecimal():
        return None

    job = api("GET", f"actions/jobs/{job_number}")
    if (
        str(job["id"]) != job_number
        or job["run_id"] != run["id"]
        or job["head_sha"] != run["head_sha"]
        or job["name"] != check["name"]
        or job["check_run_url"].rsplit("/", 1)[-1] != str(check["id"])
        or job["status"] != "completed"
        or job["conclusion"] != "cancelled"
        or job["runner_id"]
        or job["runner_name"]
        or job["steps"]
    ):
        return None
    return job


def _retry_candidate(history, run, repository, api):
    original, current = history[0], history[-1]
    # GitHub copies the result and completion time for jobs left alone by a rerun.
    if (
        not original["completed_at"]
        or current["completed_at"] != original["completed_at"]
    ):
        return None
    first_job = _unstarted_job(original, run, repository, api)
    if first_job is None or first_job["run_attempt"] != 1:
        return None
    annotations = api("GET", f"check-runs/{original['id']}/annotations")
    if not any(
        item["annotation_level"] == "failure"
        and item["message"].startswith(RUNNER_ERROR)
        for item in annotations
    ):
        return None
    if current["id"] == original["id"]:
        return first_job["id"]
    latest_job = _unstarted_job(current, run, repository, api)
    if latest_job is None or latest_job["run_attempt"] != run["run_attempt"]:
        return None
    return latest_job["id"]


def retry_missing_runners(
    event: dict, repository: str, api: Callable[[str, str], Any]
) -> dict[str, int]:
    """Retry eligible macOS jobs on master at most once each."""
    run = event["workflow_run"]
    if (
        event["action"] != "completed"
        or run["path"] != ".github/workflows/checks.yml"
        or run["event"] != "push"
        or run["head_branch"] != "master"
        or (run.get("head_repository") or {}).get("full_name") != repository
        or run["conclusion"] != "failure"
        or run["run_attempt"] not in (1, 2)
    ):
        return {}

    run_id = run["id"]
    suite = api(
        "GET",
        f"check-suites/{run['check_suite_id']}/check-runs?filter=all&per_page=100",
    )
    histories = {}
    for check in sorted(suite["check_runs"], key=lambda item: item["id"]):
        histories.setdefault(check["name"], []).append(check)

    eligible = {}
    for name in JOB_NAMES:
        if name in histories:
            job_id = _retry_candidate(histories[name], run, repository, api)
            if job_id is not None:
                eligible[name] = job_id
    if not eligible:
        return {}

    latest = api("GET", f"actions/runs/{run_id}")
    if (
        latest["run_attempt"] != run["run_attempt"]
        or latest["status"] != "completed"
        or latest["conclusion"] != "failure"
        or api("GET", "git/ref/heads/master")["object"]["sha"] != run["head_sha"]
    ):
        return {}

    # A bulk rerun is safe only when every failed job is one of the eligible checks.
    remaining = {
        name
        for name, checks in histories.items()
        if checks[-1]["conclusion"] not in {"success", "skipped"}
    }
    if (
        len(eligible) == 2
        and suite["total_count"] == len(suite["check_runs"])
        and remaining == eligible.keys()
    ):
        api("POST", f"actions/runs/{run_id}/rerun-failed-jobs")
        return eligible

    # If two eligible jobs coexist with another failure, the next completion handles
    # the second job. GitHub only accepts rerun requests for a completed workflow.
    name, job_id = next(iter(eligible.items()))
    api("POST", f"actions/jobs/{job_id}/rerun")
    return {name: job_id}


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

    jobs = retry_missing_runners(event, repository, api)
    if not jobs:
        print("No eligible macOS retry")
    for name, job in jobs.items():
        print(f"Requested a retry for {name} (job {job})")


if __name__ == "__main__":
    main()

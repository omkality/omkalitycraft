"""Retry macOS checks when GitHub could not assign a hosted runner."""

import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

JOB_NAMES = (
    "Portable startup (macos-15)",
    "Owner TUI (macos-15)",
    "Desktop UI (macos-15)",
)
RUNNER_ERROR = "The job was not acquired by Runner of type hosted"
RESULT_RECHECK_DELAYS = (2, 4, 8, 16, 30)


def _completed_jobs(run, attempt, api):
    endpoint = f"actions/runs/{run['id']}/attempts/{attempt}/jobs?per_page=100"
    records = [job for job in api("GET", endpoint)["jobs"] if job["name"] in JOB_NAMES]
    jobs = {job["name"]: job for job in records}
    if len(records) != len(JOB_NAMES) or jobs.keys() != set(JOB_NAMES):
        return None
    if any(
        job["run_id"] != run["id"]
        or job["head_sha"] != run["head_sha"]
        or job["run_attempt"] != attempt
        or job["status"] != "completed"
        or not job["conclusion"]
        or not job["completed_at"]
        for job in records
    ):
        return None
    return jobs


def _wait_for_attempt_jobs(run, api, pause):
    original = None
    for delay in (0, *RESULT_RECHECK_DELAYS):
        if delay:
            pause(delay)
        original = original or _completed_jobs(run, 1, api)
        current = (
            original
            if run["run_attempt"] == 1
            else _completed_jobs(run, run["run_attempt"], api)
        )
        if original is not None and current is not None:
            return original, current
    missing_attempt = 1 if original is None else run["run_attempt"]
    raise TimeoutError(
        f"GitHub has not published all macOS jobs for run {run['id']}, "
        f"attempt {missing_attempt}"
    )


def _unstarted(job):
    return (
        job["conclusion"] == "cancelled"
        and not job["runner_id"]
        and not job["runner_name"]
        and not job["steps"]
    )


def _runner_acquisition_failed(job, repository, api):
    if not _unstarted(job):
        return False
    prefix = f"https://api.github.com/repos/{repository}/check-runs/"
    check_url = job["check_run_url"]
    check_id = check_url.removeprefix(prefix)
    if not check_url.startswith(prefix) or not check_id.isdecimal():
        return False
    annotations = api("GET", f"check-runs/{check_id}/annotations")
    return any(
        item["annotation_level"] == "failure"
        and item["message"].startswith(RUNNER_ERROR)
        for item in annotations
    )


def _was_missing_runner(original, current, repository, api):
    # A selective rerun copies the original completion time for jobs left alone.
    return (
        current["completed_at"] == original["completed_at"]
        and _unstarted(current)
        and _runner_acquisition_failed(original, repository, api)
    )


def _retry_finished(original, current, repository, api):
    return (
        current["completed_at"] != original["completed_at"]
        and _runner_acquisition_failed(original, repository, api)
        and (
            current["conclusion"] == "success"
            or _runner_acquisition_failed(current, repository, api)
        )
    )


def retry_missing_runners(
    event: dict,
    repository: str,
    api: Callable[[str, str], Any],
    *,
    pause: Callable[[float], None] = time.sleep,
) -> dict[str, int]:
    """Retry one eligible macOS job from the current attempt, at most once per job."""
    run = event["workflow_run"]
    branch = run["head_branch"]
    if (
        event["action"] != "completed"
        or run["path"] != ".github/workflows/checks.yml"
        or run["event"] != "push"
        or branch not in ("master", "dev")
        or (run.get("head_repository") or {}).get("full_name") != repository
        or (
            run["conclusion"] != "failure"
            and not (run["run_attempt"] > 1 and run["conclusion"] == "cancelled")
        )
        or not 1 <= run["run_attempt"] <= len(JOB_NAMES)
    ):
        return {}

    original, current = _wait_for_attempt_jobs(run, api, pause)
    name = next(
        (
            name
            for name in JOB_NAMES
            if _was_missing_runner(original[name], current[name], repository, api)
        ),
        None,
    )
    if name is None:
        return {}
    # A copied cancellation can set the entire attempt's conclusion to cancelled.
    # Account for every prior retry. An earlier success must not hide a later
    # manual cancellation when three jobs originally lacked runners.
    if (
        run["conclusion"] == "cancelled"
        and sum(
            _retry_finished(original[other], current[other], repository, api)
            for other in JOB_NAMES
            if other != name
        )
        != run["run_attempt"] - 1
    ):
        return {}

    latest = api("GET", f"actions/runs/{run['id']}")
    if (
        latest["run_attempt"] != run["run_attempt"]
        or latest["status"] != "completed"
        or latest["conclusion"] != run["conclusion"]
        or api("GET", f"git/ref/heads/{branch}")["object"]["sha"] != run["head_sha"]
    ):
        return {}

    # The next completion can handle another job without retrying unrelated jobs.
    job_id = current[name]["id"]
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

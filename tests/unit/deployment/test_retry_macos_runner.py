from pathlib import Path

import pytest
import yaml

from scripts.retry_macos_runner import retry_missing_runners
from tests.fixtures.unit.deployment.macos_retry import (
    runner_retry_fixture,  # noqa: F401
)

PORTABLE = "Portable startup (macos-15)"
OWNER_TUI = "Owner TUI (macos-15)"
DESKTOP = "Desktop UI (macos-15)"


def run(runner_retry):
    return retry_missing_runners(
        {"action": "completed", "workflow_run": runner_retry.run},
        runner_retry.repository,
        runner_retry.api,
    )


@pytest.mark.parametrize("name", [PORTABLE, OWNER_TUI])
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
        pytest.param("run", {"run_attempt": 3}, False, id="retry-limit"),
        pytest.param("check", {"name": DESKTOP}, False, id="other-job"),
        pytest.param("check", {"conclusion": "failure"}, False, id="test-failure"),
        pytest.param("check", {"details_url": "100"}, False, id="unbound-job-link"),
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
def test_retry_requires_a_macos_runner_cancellation(
    runner_retry, name, subject, override, retry
):
    check, job, annotation = runner_retry.check(name)
    records = {
        "run": runner_retry.run,
        "check": check,
        "job": job,
        "annotation": annotation,
        "latest": runner_retry.latest,
        "head": runner_retry.head,
    }
    records[subject].update(override)
    assert run(runner_retry) == ({name: 100} if retry else {})
    assert runner_retry.mutations == (["actions/jobs/100/rerun"] if retry else [])


def test_two_missing_runners_retry_together_when_these_are_the_only_failures(
    runner_retry,
):
    runner_retry.check(PORTABLE)
    runner_retry.check(OWNER_TUI)
    runner_retry.check(DESKTOP, conclusion="success")
    assert run(runner_retry) == {PORTABLE: 100, OWNER_TUI: 101}
    assert runner_retry.mutations == ["actions/runs/41/rerun-failed-jobs"]


def test_unrelated_failure_requires_a_selective_retry(runner_retry):
    runner_retry.check(PORTABLE)
    runner_retry.check(OWNER_TUI)
    runner_retry.check(DESKTOP, conclusion="failure")
    assert run(runner_retry) == {PORTABLE: 100}
    assert runner_retry.mutations == ["actions/jobs/100/rerun"]


def test_second_attempt_selects_only_the_mac_job_whose_result_was_copied(runner_retry):
    runner_retry.run["run_attempt"] = 2
    runner_retry.check(PORTABLE)
    runner_retry.check(OWNER_TUI)
    runner_retry.check(PORTABLE, attempt=2, completed_at="second")
    runner_retry.check(OWNER_TUI, attempt=2)
    assert run(runner_retry) == {OWNER_TUI: 103}
    assert runner_retry.mutations == ["actions/jobs/103/rerun"]


def test_originally_successful_job_has_no_retry_due_to_later_cancellation(runner_retry):
    runner_retry.run["run_attempt"] = 2
    runner_retry.check(PORTABLE, conclusion="success")
    runner_retry.check(PORTABLE, attempt=2, completed_at="second")
    assert run(runner_retry) == {}
    assert runner_retry.mutations == []


def test_both_target_jobs_have_no_dependents():
    workflow = Path(__file__).resolve().parents[3] / ".github/workflows/checks.yml"
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    for job in jobs.values():
        needs = job.get("needs", [])
        if isinstance(needs, str):
            needs = [needs]
        assert not {"portable", "owner_tui"}.intersection(needs)

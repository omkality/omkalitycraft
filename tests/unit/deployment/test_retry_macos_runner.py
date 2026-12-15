from pathlib import Path

import pytest
import yaml

from scripts.retry_macos_runner import RESULT_RECHECK_DELAYS, retry_missing_runners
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
        pause=runner_retry.pauses.append,
    )


@pytest.mark.parametrize("name", [PORTABLE, OWNER_TUI, DESKTOP])
@pytest.mark.parametrize(
    ("subject", "override", "retry"),
    [
        pytest.param("job", {}, True, id="confirmed-runner-cancellation"),
        pytest.param("job", {"runner_id": None}, True, id="unassigned-runner"),
        pytest.param("run", {"event": "pull_request"}, False, id="pull-request"),
        pytest.param("run", {"head_branch": "feature"}, False, id="feature-branch"),
        pytest.param(
            "run", {"head_repository": {"full_name": "fork/project"}}, False, id="fork"
        ),
        pytest.param("run", {"run_attempt": 4}, False, id="retry-limit"),
        pytest.param(
            "run", {"conclusion": "cancelled"}, False, id="cancelled-first-run"
        ),
        pytest.param("job", {"conclusion": "failure"}, False, id="test-failure"),
        pytest.param("job", {"check_run_url": "100"}, False, id="unbound-check-link"),
        pytest.param(
            "annotation", {"annotation_level": "notice"}, False, id="capacity-notice"
        ),
        pytest.param("annotation", {"message": "Cancelled"}, False, id="manual-cancel"),
        pytest.param("job", {"runner_id": 123}, False, id="runner-assigned"),
        pytest.param(
            "job", {"steps": [{"name": "Set up job"}]}, False, id="job-started"
        ),
        pytest.param("latest", {"run_attempt": 2}, False, id="already-retried"),
        pytest.param("head", {"sha": "def"}, False, id="branch-advanced"),
    ],
)
def test_retry_requires_a_macos_runner_cancellation(
    runner_retry, name, subject, override, retry
):
    job, annotation = runner_retry.job(name)
    for other in (PORTABLE, OWNER_TUI, DESKTOP):
        if other != name:
            runner_retry.job(other, conclusion="success")
    records = {
        "run": runner_retry.run,
        "job": job,
        "annotation": annotation,
        "latest": runner_retry.latest,
        "head": runner_retry.head,
    }
    records[subject].update(override)
    assert run(runner_retry) == ({name: 100} if retry else {})
    assert runner_retry.mutations == (["actions/jobs/100/rerun"] if retry else [])


def test_does_not_retry_other_macos_job_without_a_runner(runner_retry):
    runner_retry.job(PORTABLE, conclusion="success")
    runner_retry.job(OWNER_TUI, conclusion="success")
    runner_retry.job(DESKTOP, conclusion="success")
    runner_retry.job("Release candidate (macos-15)")
    assert run(runner_retry) == {}
    assert runner_retry.mutations == []


@pytest.mark.parametrize("other_conclusion", ["success", "failure", "cancelled"])
def test_first_attempt_retries_only_one_job(runner_retry, other_conclusion):
    runner_retry.job(PORTABLE)
    runner_retry.job(OWNER_TUI)
    runner_retry.job(DESKTOP, conclusion=other_conclusion)
    assert run(runner_retry) == {PORTABLE: 100}
    assert runner_retry.mutations == ["actions/jobs/100/rerun"]


@pytest.mark.parametrize("portable_result", ["success", "cancelled"])
@pytest.mark.parametrize("delay_polls", [0, 2])
@pytest.mark.parametrize("run_result", ["failure", "cancelled"])
def test_second_attempt_waits_for_current_owner_job(
    runner_retry, portable_result, delay_polls, run_result
):
    runner_retry.run.update(run_attempt=2, conclusion=run_result)
    runner_retry.job(PORTABLE)
    runner_retry.job(OWNER_TUI)
    runner_retry.job(
        PORTABLE, attempt=2, completed_at="second", conclusion=portable_result
    )
    owner_copy, _ = runner_retry.job(OWNER_TUI, attempt=2)
    for attempt in (1, 2):
        runner_retry.job(DESKTOP, attempt=attempt, conclusion="success")
    runner_retry.hidden_polls[owner_copy["id"]] = delay_polls
    assert run(runner_retry) == {OWNER_TUI: owner_copy["id"]}
    assert runner_retry.mutations == [f"actions/jobs/{owner_copy['id']}/rerun"]
    assert runner_retry.pauses == list(RESULT_RECHECK_DELAYS[:delay_polls])


def test_manual_cancellation_of_retry_does_not_restart_other_job(runner_retry):
    runner_retry.run.update(run_attempt=2, conclusion="cancelled")
    runner_retry.job(PORTABLE)
    runner_retry.job(OWNER_TUI)
    portable_retry, annotation = runner_retry.job(
        PORTABLE, attempt=2, completed_at="second"
    )
    portable_retry["runner_id"] = 123
    annotation["message"] = "The workflow was cancelled."
    runner_retry.job(OWNER_TUI, attempt=2)
    for attempt in (1, 2):
        runner_retry.job(DESKTOP, attempt=attempt, conclusion="success")
    assert run(runner_retry) == {}
    assert runner_retry.mutations == []


@pytest.mark.parametrize("result", ["success", "cancelled", "manual", "failure"])
def test_third_attempt_retries_only_the_untouched_desktop_job(runner_retry, result):
    runner_retry.run.update(run_attempt=3, conclusion="cancelled")
    for name in (PORTABLE, OWNER_TUI, DESKTOP):
        runner_retry.job(name)
    runner_retry.job(PORTABLE, attempt=3, completed_at="second", conclusion="success")
    owner, annotation = runner_retry.job(OWNER_TUI, attempt=3, completed_at="third")
    if result == "manual":
        annotation["message"] = "The workflow was cancelled."
    else:
        owner["conclusion"] = result
    desktop, _ = runner_retry.job(DESKTOP, attempt=3)
    runner_retry.hidden_polls[desktop["id"]] = 1
    expected = result in ("success", "cancelled")
    assert run(runner_retry) == ({DESKTOP: desktop["id"]} if expected else {})
    assert runner_retry.mutations == (
        [f"actions/jobs/{desktop['id']}/rerun"] if expected else []
    )
    assert runner_retry.pauses == [RESULT_RECHECK_DELAYS[0]]


def test_does_not_retry_desktop_twice(runner_retry):
    runner_retry.run.update(run_attempt=2)
    for attempt in (1, 2):
        runner_retry.job(PORTABLE, attempt=attempt, conclusion="success")
        runner_retry.job(OWNER_TUI, attempt=attempt, conclusion="success")
        runner_retry.job(DESKTOP, attempt=attempt, completed_at=str(attempt))
    assert run(runner_retry) == {}
    assert runner_retry.mutations == []


def test_first_attempt_waits_for_all_results(runner_retry):
    portable, _ = runner_retry.job(PORTABLE)
    owner, _ = runner_retry.job(OWNER_TUI)
    runner_retry.job(DESKTOP, conclusion="success")
    runner_retry.hidden_polls[owner["id"]] = 1
    assert run(runner_retry) == {PORTABLE: portable["id"]}
    assert runner_retry.mutations == [f"actions/jobs/{portable['id']}/rerun"]
    assert runner_retry.pauses == [RESULT_RECHECK_DELAYS[0]]


@pytest.mark.parametrize(
    "override",
    [
        {"run_id": 45},
        {"run_attempt": 1},
        {"head_sha": "different"},
        {"status": "in_progress"},
        {"completed_at": None},
    ],
)
def test_second_attempt_cannot_use_an_unbound_or_incomplete_job(runner_retry, override):
    runner_retry.run["run_attempt"] = 2
    for attempt in (1, 2):
        runner_retry.job(DESKTOP, attempt=attempt, conclusion="success")
    runner_retry.job(PORTABLE)
    runner_retry.job(OWNER_TUI)
    runner_retry.job(PORTABLE, attempt=2, completed_at="second", conclusion="success")
    owner_copy, _ = runner_retry.job(OWNER_TUI, attempt=2)
    owner_copy.update(override)
    with pytest.raises(TimeoutError, match="attempt 2"):
        run(runner_retry)
    assert runner_retry.mutations == []
    assert runner_retry.pauses == list(RESULT_RECHECK_DELAYS)


def test_second_attempt_times_out_instead_of_using_an_old_job_id(runner_retry):
    runner_retry.run["run_attempt"] = 2
    for attempt in (1, 2):
        runner_retry.job(DESKTOP, attempt=attempt, conclusion="success")
    runner_retry.job(PORTABLE)
    runner_retry.job(OWNER_TUI)
    runner_retry.job(PORTABLE, attempt=2, completed_at="second", conclusion="success")
    with pytest.raises(TimeoutError, match="attempt 2"):
        run(runner_retry)
    assert runner_retry.mutations == []
    assert runner_retry.pauses == list(RESULT_RECHECK_DELAYS)


def test_originally_successful_job_has_no_retry_due_to_later_cancellation(runner_retry):
    runner_retry.run["run_attempt"] = 2
    for attempt in (1, 2):
        runner_retry.job(DESKTOP, attempt=attempt, conclusion="success")
    runner_retry.job(PORTABLE, conclusion="success")
    runner_retry.job(OWNER_TUI, conclusion="success")
    runner_retry.job(PORTABLE, attempt=2, completed_at="second")
    runner_retry.job(OWNER_TUI, attempt=2, conclusion="success")
    assert run(runner_retry) == {}
    assert runner_retry.mutations == []


def test_target_jobs_have_no_dependents():
    workflow = Path(__file__).resolve().parents[3] / ".github/workflows/checks.yml"
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    for job in jobs.values():
        needs = job.get("needs", [])
        if isinstance(needs, str):
            needs = [needs]
        assert not {"portable", "owner_tui", "desktop"}.intersection(needs)


def test_retry_workflow_subscribes_to_dev_and_master():
    workflow = (
        Path(__file__).resolve().parents[3]
        / ".github/workflows/retry-macos-startup.yml"
    )
    trigger = yaml.load(workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert set(trigger["on"]["workflow_run"]["branches"]) == {"dev", "master"}
    condition = trigger["jobs"]["retry"]["if"]
    assert "run_attempt > 1" in condition
    assert "run_attempt < 4" in condition

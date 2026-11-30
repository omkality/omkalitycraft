import json

import pytest

from omk.backups.offsite_process import OffsiteError
from omk.owner.admin import AdminError
from omk.owner.storage import project_return as journal
from tests.fixtures.unit.game.project_policy import prepared as policy_prepared
from tests.fixtures.unit.storage.project_return import candidate_destination, operation

__all__ = ["candidate_destination", "operation", "policy_prepared"]


def prepare(p, root=None):
    return journal.prepare_candidate(
        p.config,
        p.operation,
        p.candidate if root is None else root,
        checkpoint=lambda: p.fence,
        candidate_checkpoint=lambda: p.candidate_fence,
    )


def verify(p):
    return journal.verify_candidate(
        p.config,
        p.operation,
        checkpoint=lambda: p.fence,
        candidate_checkpoint=lambda: p.candidate_fence,
    )


def finish_return(p):
    journal.run(p.config, p.operation, checkpoint=lambda: p.fence)


def files_and_modes(root):
    return {
        path.relative_to(root).as_posix(): (
            path.read_bytes(),
            path.stat().st_mode & 0o777,
        )
        for path in root.rglob("*")
        if path.is_file()
    }


def test_materialized_candidate_has_selected_world_and_current_policy(
    candidate_destination,
):
    p = candidate_destination
    finish_return(p)
    game = p.target / journal.raw.GAME
    before = files_and_modes(game)
    result = prepare(p)
    assert result["candidate_stage"] == "files-verified"
    assert result["quarantine_required"] and not result["boot_allowed"]
    assert not result["ready_for_players"]
    assert files_and_modes(p.candidate) == before == files_and_modes(game)
    assert (
        p.candidate / "lab-world/progress.dat"
    ).read_bytes() == b"historical progress"
    assert json.loads((p.candidate / "ops.json").read_text()) == []
    assert json.loads((p.candidate / "banned-players.json").read_text()) == [
        {"name": "guest"}
    ]
    for name in journal.CANDIDATE_DIRECTORIES:
        path = p.candidate / name
        assert path.is_dir() and path.stat().st_mode & 0o777 == 0o700
    assert verify(p) == result


def test_unverified_return_cannot_create_a_game_copy(candidate_destination):
    p = candidate_destination
    with pytest.raises(AdminError, match="verified project return"):
        prepare(p)
    assert not list(p.candidate.iterdir())


def test_candidate_cannot_alias_the_frozen_source(candidate_destination):
    p = candidate_destination
    finish_return(p)
    before = files_and_modes(p.current)
    with pytest.raises(AdminError, match="must be separate"):
        prepare(p, root=p.current)
    assert files_and_modes(p.current) == before


def test_lost_completion_can_confirm_a_full_copy_without_writing_it_again(
    candidate_destination,
    monkeypatch,
):
    p = candidate_destination
    finish_return(p)
    save = journal._save

    def lose_completion(config, record, phase):
        if record["candidate"]["stage"] == "files-verified":
            raise OSError("lost completion")
        save(config, record, phase)

    monkeypatch.setattr(journal, "_save", lose_completion)
    with pytest.raises(OSError, match="lost completion"):
        prepare(p)
    assert journal.status(p.config, p.operation)["candidate_stage"] == "copy-requested"
    with pytest.raises(AdminError, match="copy already requested"):
        prepare(p)
    monkeypatch.setattr(journal, "_save", save)
    with monkeypatch.context() as context:
        context.setattr(
            journal.raw, "copy_file", lambda *a: pytest.fail("repeated copy")
        )
        assert verify(p)["candidate_stage"] == "files-verified"


def test_partial_copy_requires_a_new_return_operation(
    candidate_destination, monkeypatch
):
    p = candidate_destination
    finish_return(p)
    copy_file = journal.raw.copy_file

    def partial(*args):
        copy_file(*args)
        raise OSError("interrupted copy")

    monkeypatch.setattr(journal.raw, "copy_file", partial)
    with pytest.raises(OSError, match="interrupted copy"):
        prepare(p)
    before = files_and_modes(p.candidate)
    assert len(before) == 1
    with pytest.raises(AdminError, match="copy already requested"):
        prepare(p)
    with pytest.raises(OffsiteError, match="layout"):
        verify(p)
    assert files_and_modes(p.candidate) == before


@pytest.mark.parametrize(
    "change", ["extra-file", "runtime-mode", "directory-mode", "volume"]
)
def test_candidate_rejects_drift_after_copy(candidate_destination, change):
    p = candidate_destination
    finish_return(p)
    prepare(p)
    if change == "extra-file":
        (p.candidate / ".omk/tmp/extra").write_text("unexpected")
    elif change == "runtime-mode":
        path = p.candidate / "mods/versioned.jar"
        path.chmod((path.stat().st_mode & 0o777) ^ 0o100)
    elif change == "directory-mode":
        (p.candidate / ".omk/tmp").chmod(0o755)
    else:
        p.candidate_fence["volume"] = "different volume"
    with pytest.raises((AdminError, OffsiteError)):
        verify(p)

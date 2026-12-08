import copy
from types import SimpleNamespace

import pytest

from omk.backups.offsite_process import OffsiteError
from omk.distribution import component_archive as archive
from omk.owner.storage import (
    dj2_release_source,
    project_export,
    project_return,
    project_stage,
)
from tests.fixtures.unit.game.project_policy import prepared as policy_prepared
from tests.fixtures.unit.storage.project_export import (
    clients,
    fixture,
    release_context,
    reviewed_server_source,
)

__all__ = [
    "clients",
    "fixture",
    "policy_prepared",
    "release_context",
    "reviewed_server_source",
]


def put_runtime(root, files):
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def plan_args(fixture, export):
    return {
        "operation": "d" * 32,
        "world": "lab-world",
        "selection": {
            "project_sha256": archive.digest(fixture.out / "project.json"),
            "release_identity": export["manifest"]["release_identity"],
        },
        "settings": fixture.args["settings"],
    }


@pytest.mark.parametrize(
    ("file", "fault", "error"),
    [
        ("mods/OmkalityCore-0.3.19.jar", b"wrong core", "OmkalityCore differs"),
        ("mods/1.12.2/OmkalityPackFix.jar", b"older fix", "DJ2Fix differs"),
        ("mods/OmkalityDJ2Fix-0.1.20.jar", b"second fix", "exactly one DJ2Fix"),
        ("config/omkalitycore-profile.properties", b"older profile", "profile differs"),
    ],
)
def test_declared_commit_is_checked_before_capture_and_stage(
    fixture, release_context, reviewed_server_source, tmp_path, file, fault, error
):
    checkout = reviewed_server_source
    runtime = {**checkout.runtime, file: fault}
    put_runtime(fixture.args["game"], runtime)
    context = {**release_context, "source_commit": checkout.commit}
    arguments = {"release_context": context, **fixture.client_args, **fixture.args}
    with pytest.raises(OffsiteError, match=error):
        project_export.capture(
            fixture.out, source_repository=checkout.repository, **arguments
        )
    assert not fixture.out.exists()

    # Previously written schema-2 exports still open for inspection, but a checked
    # return independently rejects the wrong runtime before it creates a plan.
    export = project_export.capture(fixture.out, **arguments)
    target = tmp_path / "return-target"
    target.mkdir(mode=0o700)
    with pytest.raises(OffsiteError, match=error):
        project_stage.plan(
            fixture.out,
            target,
            source_repository=checkout.repository,
            **plan_args(fixture, export),
        )
    assert not list(target.iterdir())


def test_matching_commit_is_saved_and_checked_again_before_writes(
    fixture, release_context, reviewed_server_source, tmp_path, monkeypatch
):
    checkout = reviewed_server_source
    put_runtime(fixture.args["game"], checkout.runtime)
    checkout.pins.write_bytes(b"working tree contents are irrelevant")
    checkout.profile.write_bytes(b"uncommitted profile")
    export = project_export.capture(
        fixture.out,
        source_repository=checkout.repository,
        release_context={**release_context, "source_commit": checkout.commit},
        **fixture.client_args,
        **fixture.args,
    )
    target = tmp_path / "return-target"
    target.mkdir(mode=0o700)
    plan = project_stage.plan(
        fixture.out,
        target,
        source_repository=checkout.repository,
        **plan_args(fixture, export),
    )
    assert plan["server_source"] == {
        name: archive.digest(fixture.args["game"] / name) for name in checkout.runtime
    }
    tampered = copy.deepcopy(plan)
    tampered["server_source"]["mods/OmkalityCore-0.3.19.jar"] = "a" * 64
    with pytest.raises(OffsiteError, match="saved source verification"):
        project_stage.stage(fixture.out, target, expected=tampered)
    assert not list(target.iterdir())

    monkeypatch.setattr(
        dj2_release_source, "_git", lambda *_: pytest.fail("Git only runs at planning")
    )
    result = project_stage.stage(fixture.out, target, expected=plan)
    assert result["quarantine_required"] and not result["boot_allowed"]
    assert project_stage.verify(fixture.out, target, expected=plan)["verified"]


def test_unknown_commit_does_not_fall_back_to_checkout_head(reviewed_server_source):
    checkout = reviewed_server_source
    with pytest.raises(OffsiteError, match="selected Git commit"):
        dj2_release_source.verify(checkout.repository, "9" * 40, {})


def test_different_case_of_mods_directory_is_not_a_forge_location(
    reviewed_server_source, tmp_path
):
    checkout = reviewed_server_source
    in_wrong_directory = {
        name.replace("mods/", "MODS/", 1): content
        for name, content in checkout.runtime.items()
    }
    put_runtime(tmp_path, in_wrong_directory)
    inventory = archive.inventory(tmp_path, in_wrong_directory, 1024**2)
    with pytest.raises(OffsiteError, match="exactly one OmkalityCore"):
        dj2_release_source.verify(checkout.repository, checkout.commit, inventory)


def test_owner_return_preserves_source_verification_in_the_journal(
    policy_prepared, reviewed_server_source, tmp_path
):
    prepared = policy_prepared
    checkout = reviewed_server_source
    inputs = prepared.capture_inputs
    historical = prepared.raw["selection"]["release_identity"]
    put_runtime(inputs.args["game"], checkout.runtime)
    inputs.out = tmp_path / "checked-export"
    export = project_export.capture(
        inputs.out,
        release_context={
            "source_commit": checkout.commit,
            "client_manifests": historical["client_manifests"],
            "declared_state_contract": historical["declared_state_contract"],
        },
        source_repository=checkout.repository,
        **inputs.client_args,
        **inputs.args,
    )
    target = tmp_path / "checked-target"
    target.mkdir(mode=0o700)
    private = tmp_path / "owner"
    private.mkdir(mode=0o700)
    config = SimpleNamespace(private=private, servers={"dj2": prepared.current})

    def checkpoint():
        return {"target": "isolated-return", "source": "stopped-fixture"}

    plan = project_return.plan(
        config,
        "dj2",
        inputs.out,
        target,
        prepared.current,
        checkpoint=checkpoint,
        source_repository=checkout.repository,
        **plan_args(inputs, export),
    )
    operation = plan["operation"]
    record = project_return.read(config, operation)
    assert set(record["raw"]["server_source"]) == set(checkout.runtime)
    assert project_return.run(config, operation, checkpoint=checkpoint)[
        "files_verified"
    ]
    assert project_return.verify(config, operation, checkpoint=checkpoint)[
        "files_verified"
    ]

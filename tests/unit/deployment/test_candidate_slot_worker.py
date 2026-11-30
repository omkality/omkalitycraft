import sys

import pytest

from omk.backups.cold_backup_worker import digest
from omk.backups.offsite_process import OffsiteError
from omk.deployment import candidate_slot_worker as worker
from tests.fixtures.unit.deployment.candidate_slot_worker import inputs, project_inputs

__all__ = ["inputs", "project_inputs"]


def test_readonly_proof_binds_ports_runtime_receipt_and_artifacts(inputs):
    request, source, storage, root, _, receipt = inputs
    before = {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }
    value = worker.execute(request, source, storage, root)
    assert value["runtime_receipt_sha256"] == digest(receipt) and value[
        "binding_sha256"
    ] == digest(request["binding"])
    assert before == {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.mark.skipif(sys.platform != "linux", reason="Linux candidate volume modes")
def test_project_proof_rechecks_both_inventories_before_boot(project_inputs):
    request, root = project_inputs
    proof = worker.execute(request, target=root)
    assert proof["runtime_receipt_sha256"] == digest(request["project"])
    assert proof["binding_sha256"] == digest(request["binding"])


@pytest.mark.skipif(sys.platform != "linux", reason="Linux candidate volume modes")
@pytest.mark.parametrize(
    ("name", "alter", "error"),
    [
        ("world/level.dat", lambda path: path.write_bytes(b"changed"), "content"),
        ("world/level.dat", lambda path: path.chmod(0o644), "private mode"),
        ("forge.jar", lambda path: path.write_bytes(b"changed"), "content"),
        (".omk/tmp/extra", lambda path: path.mkdir(), "layout"),
    ],
)
def test_project_proof_refuses_changed_volume(project_inputs, name, alter, error):
    request, root = project_inputs
    alter(root / name)
    with pytest.raises(OffsiteError, match=error):
        worker.execute(request, target=root)


@pytest.mark.parametrize(
    "change",
    [
        "offline",
        "rcon",
        "game-port",
        "rcon-port",
        "server-ip",
        "duplicate",
        "forge",
        "agent",
        "logging",
        "template",
    ],
)
def test_bad_launch_binding_or_pins_refused(inputs, change):
    request, source, storage, root, profiles, _ = inputs
    path = root / "server.properties"
    text = path.read_text()
    replacements = {
        "offline": ("online-mode=true", "online-mode=false"),
        "rcon": ("enable-rcon=true", "enable-rcon=false"),
        "game-port": ("server-port=25576", "server-port=25565"),
        "rcon-port": ("rcon.port=25575", "rcon.port=25574"),
        "server-ip": ("server-ip=", "server-ip=127.0.0.1"),
    }
    if change in replacements:
        path.write_text(text.replace(*replacements[change]))
    elif change == "duplicate":
        path.write_text(text + "server-port=25576\n")
    elif change == "template":
        (profiles / "forge112-server.json").write_text("{}")
    else:
        (
            root
            / {
                "forge": "forge.jar",
                "agent": ".omk/authlib-injector.jar",
                "logging": "libraries/log4j.jar",
            }[change]
        ).write_bytes(b"changed")
    with pytest.raises(ValueError):
        worker.execute(request, source, storage, root)

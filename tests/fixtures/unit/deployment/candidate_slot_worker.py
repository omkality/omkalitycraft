"""Test dependencies for candidate slot worker."""

import hashlib
import json

import pytest

from omk.backups.cold_backup_worker import digest
from omk.deployment import candidate_slot_worker as worker


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    root = tmp_path / "target"
    root.mkdir()
    (root / "server.properties").write_text(
        "server-port=25576\nrcon.port=25575\nenable-rcon=true\nonline-mode=true\nserver-ip=\n"
    )
    source, storage = tmp_path / "source", tmp_path / "store"
    source.mkdir()
    storage.mkdir()
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    monkeypatch.setattr(worker, "PROFILE_ROOT", profiles)
    receipts = {"operation": "a" * 32, "runtime_prepared": True}
    monkeypatch.setattr(
        worker.resource_reset_runtime, "execute", lambda request, *a: receipts
    )

    def artifact(name):
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(name.encode())
        return {"path": name, "sha256": hashlib.sha256(name.encode()).hexdigest()}

    profile = {
        "forge": artifact("forge.jar"),
        "agent": artifact(".omk/authlib-injector.jar"),
    }
    logging = {"artifacts": [artifact("libraries/log4j.jar")]}
    a = json.dumps(profile).encode()
    b = json.dumps(logging).encode()
    (profiles / "forge112-server.json").write_bytes(a)
    (profiles / "log4j-java8.json").write_bytes(b)
    request = {
        "runtime": {"expected": "delegated-cold-proof"},
        "binding": {
            "game_container_port": 25576,
            "rcon_container_port": 25575,
            "template_sha256": hashlib.sha256(a).hexdigest(),
            "logging_sha256": hashlib.sha256(b).hexdigest(),
        },
    }
    return request, source, storage, root, profiles, receipts


@pytest.fixture
def project_inputs(inputs):
    request, _, _, root, _, _ = inputs
    root.chmod(0o700)
    for name in (".omk/tmp", ".omk/java-home", "world"):
        (root / name).mkdir(mode=0o700)
    level = root / "world/level.dat"
    world_data = b"fixture world"
    level.write_bytes(world_data)
    level.chmod(0o600)
    world = {
        "world/level.dat": {
            "bytes": len(world_data),
            "sha256": hashlib.sha256(world_data).hexdigest(),
        }
    }
    runtime = {}
    modes = {}
    for file in root.rglob("*"):
        if file.is_file() and file != level:
            path = file.relative_to(root).as_posix()
            payload = file.read_bytes()
            runtime[path] = {
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            modes[path] = file.stat().st_mode & 0o777
    return {
        "binding": request["binding"],
        "project": {
            "world": "world",
            "runtime_bytes": 1000,
            "world_bytes": 1000,
            "runtime_sha256": digest({"files": runtime, "modes": modes}),
            "world_sha256": digest(world),
        },
    }, root

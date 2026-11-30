"""Binding files, boot receipts and proxy observations for ingress handoff tests."""

import copy
import json
from types import SimpleNamespace

import pytest

from omk.deployment import ingress, ingress_rebind, ingress_template
from omk.owner import admin_backups as backups
from omk.owner.admin import AdminError
from tests.fixtures.unit.owner.operator_commands import config


def write_targets(cfg, entries, *, replacement=False):
    """Prepare one owner-owned binding file and return its exact bytes."""
    path = cfg.private / (
        backups.NEXT_TARGET_FILE if replacement else backups.TARGET_FILE
    )
    text = "# Привязка\r\nschema=1\r\n"
    for key, entry in entries.items():
        text += "[servers." + key + "]\r\n"
        text += "".join(
            f"{name}={json.dumps(value)}\r\n" for name, value in entry.items()
        )
    raw = text.encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    return raw


@pytest.fixture
def handoff(tmp_path, monkeypatch):
    cfg, path = config(tmp_path)
    prior = {
        "container": "dj2-old",
        "data_volume": "world-old",
        "store_volume": "backup-store",
        "source_owner": "owner-old",
        "store_owner": "owner-store",
        "world": "world",
        "image": "java:8@sha256:" + "a" * 64,
        "release": "old",
        "label": "omkality.test",
    }
    new = {
        **prior,
        "container": "dj2-next",
        "data_volume": "world-new",
        "source_owner": "owner-next",
        "release": "next",
    }
    active = cfg.private / backups.TARGET_FILE
    draft = cfg.private / backups.NEXT_TARGET_FILE
    initial = write_targets(cfg, {"dj2": prior})
    proposed = write_targets(cfg, {"dj2": new}, replacement=True)
    state = SimpleNamespace(
        closed=True,
        sessions=0,
        old_running=False,
        new_running=True,
        candidate_boot="initial",
        proxy_boot="initial",
        address="172.17.0.4",
        alias="dj2-stable",
        writes=[],
    )

    def snapshot(target, binding):
        old = target["container"] == prior["container"]
        return {
            "container": target["container"] + "-id",
            "running": state.old_running if old else state.new_running,
            "started": "old-boot" if old else state.candidate_boot,
            "data_volume": target["data_volume"],
        }

    def capture(config, server, policy=None, *, replacement=False):
        target = backups.target_for(config, server, replacement=replacement)
        return {
            "spec": {"backend": state.alias} if state.alias else {},
            "target": target,
            "policy": policy or ingress_template.settings({}),
            "config_sha256": "c" * 64,
            "rcon_port": 25575,
            "proxy": {
                "id": "proxy",
                "started": state.proxy_boot,
                "source_id": snapshot(target, {})["container"],
            },
        }

    def worker(
        config, value, action="status", *, source_required=False, operation=None
    ):
        if action != "status":
            state.writes.append(action)
            state.closed = action == "close"
        return {
            "closed": state.closed,
            "sessions": state.sessions,
            "address": state.address,
            "backend_up": not state.closed,
            "config_sha256": value["config_sha256"],
            "properties_sha256": "e" * 64 if source_required else None,
        }

    def ready(value, binding):
        started = snapshot(value["target"], binding)
        if not started["running"]:
            raise AdminError("Source boot lacks clean readiness")
        return started

    monkeypatch.setattr(ingress.deployment, "capture", capture)
    monkeypatch.setattr(ingress, "worker", worker)
    monkeypatch.setattr(ingress, "backend_address", lambda _: "172.17.0.4")
    monkeypatch.setattr(ingress, "running_source", ready)
    monkeypatch.setattr(ingress, "source_ready", lambda c, s, value: ready(value, {}))
    monkeypatch.setattr(ingress.maintenance, "binding", lambda *_: {"port": 25577})
    monkeypatch.setattr(ingress.maintenance, "snapshot", snapshot)
    monkeypatch.setattr(ingress.maintenance, "credential", lambda *_: (None, None))
    monkeypatch.setattr(
        ingress_rebind,
        "RecoveryConsole",
        lambda *_: SimpleNamespace(ready=lambda: None),
    )
    return SimpleNamespace(
        cfg=cfg,
        path=path,
        active=active,
        draft=draft,
        initial=initial,
        proposed=proposed,
        prior=copy.deepcopy(prior),
        new=copy.deepcopy(new),
        state=state,
    )

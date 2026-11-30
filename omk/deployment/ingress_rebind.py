"""Adopt an owner-prepared source with one atomic write while ingress is closed."""

import hashlib
import re
from datetime import UTC, datetime

from omk.backups.backup_store import _sync_directory
from omk.deployment import ingress
from omk.labs.recovery.recovery_console import RecoveryConsole
from omk.owner import (
    admin_backups as backups,
    admin_maintenance as maintenance,
)
from omk.owner.admin import (
    AdminError,
    _private_path,
    _require_private,
    _write_private_text,
)
from omk.owner.panels import owner_volumes


def _read(config, *, replacement=False):
    name = backups.NEXT_TARGET_FILE if replacement else backups.TARGET_FILE
    path = _private_path(config.private, name)
    _require_private(path, secret=True)
    if path.stat().st_nlink != 1:
        raise AdminError("Ingress handoff requires unlinked backup bindings")
    return backups.read_targets(config, replacement=replacement)


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _bindings(config, server):
    prior_raw, prior = _read(config)
    next_raw, proposed = _read(config, replacement=True)
    if (
        server not in prior
        or server not in proposed
        or {k: v for k, v in prior.items() if k != server}
        != {k: v for k, v in proposed.items() if k != server}
    ):
        raise AdminError("Change exactly the selected server in backups-next.toml")
    old, new = prior[server], proposed[server]
    if (
        old["container"] == new["container"]
        or old["data_volume"] == new["data_volume"]
        or any(
            old.get(k) != new.get(k) for k in ("world", "store_volume", "store_owner")
        )
    ):
        raise AdminError(
            "Use a separate source with the same world name and backup store"
        )
    for name in sorted(owner_volumes.FILES):
        path = _private_path(config.private, name)
        if path.exists() or path.is_symlink() or path.is_junction():
            for entry in owner_volumes.document(config, name).values():
                owner_volumes.validate_entry(entry, name)
                if entry["data_volume"] == new["data_volume"]:
                    raise AdminError(
                        "The next source volume aliases a restore or reset target"
                    )
    return prior_raw, next_raw


def _drained(state):
    if not state["closed"] or state["sessions"] != 0:
        raise AdminError(
            "Ingress handoff requires closed and drained player connections"
        )


def _observe(config, server, policy=None):
    prior_raw, next_raw = _bindings(config, server)
    old, state = ingress.capture(config, server, policy=policy, closed=True)
    _drained(state)
    if "backend" not in old["spec"]:
        raise AdminError(
            "Configure an explicit stable ingress backend name before handoff"
        )
    binding = maintenance.binding(config, server)
    stopped = maintenance.snapshot(old["target"], binding)
    if stopped["running"] or stopped["container"] != old["proxy"]["source_id"]:
        raise AdminError("Ingress handoff requires the previous source to be stopped")
    new = ingress.deployment.capture(config, server, old["policy"], replacement=True)
    old_proxy = {key: val for key, val in old["proxy"].items() if key != "source_id"}
    new_proxy = {key: val for key, val in new["proxy"].items() if key != "source_id"}
    if (
        old_proxy != new_proxy
        or old["spec"] != new["spec"]
        or old["config_sha256"] != new["config_sha256"]
        or old["rcon_port"] != new["rcon_port"]
        or old["proxy"]["source_id"] == new["proxy"]["source_id"]
    ):
        raise AdminError("Ingress handoff must keep the same proxy and private bridge")
    ready = ingress.running_source(new, binding)
    console, password = maintenance.credential(config, server)
    RecoveryConsole(console, password).ready()
    closed = ingress.worker(config, new, source_required=True)
    _drained(closed)
    if closed["address"] != ingress.backend_address(new):
        raise AdminError(
            "Wait for the stable backend name to resolve to the next source"
        )
    if (
        maintenance.binding(config, server) != binding
        or maintenance.snapshot(old["target"], binding) != stopped
        or maintenance.snapshot(new["target"], binding) != ready
        or ingress.deployment.capture(config, server, old["policy"], replacement=True)
        != new
        or (_read(config)[0], _read(config, replacement=True)[0])
        != (prior_raw, next_raw)
    ):
        raise AdminError(
            "Ingress handoff sources or bindings changed during inspection"
        )
    replacement = {
        "prior_sha256": _digest(prior_raw),
        "next_sha256": _digest(next_raw),
        "prior_source": stopped,
        "deployment": new,
    }
    return old, closed, ready, replacement, next_raw


def validate_record(record):
    """Validate the extra metadata for a closed source handoff journal."""
    item = record["replacement"]
    if (
        not isinstance(item, dict)
        or set(item) != {"prior_sha256", "next_sha256", "prior_source", "deployment"}
        or any(
            not isinstance(item[key], str)
            or not re.fullmatch(r"[a-f0-9]{64}", item[key])
            for key in ("prior_sha256", "next_sha256")
        )
        or item["prior_sha256"] == item["next_sha256"]
        or not isinstance(item["prior_source"], dict)
        or not isinstance(item["deployment"], dict)
        or not isinstance(record["readiness"], dict)
    ):
        raise AdminError("Invalid ingress handoff journal")


def plan(config, server, operation, policy):
    """Save the closed source, the ready replacement boot and the exact file hashes."""
    ingress.operations_clear(config, server)
    old, before, ready, replacement, _ = _observe(config, server)
    r = {
        "schema": 1,
        "operation": operation,
        "server": server,
        "wanted": "rebind",
        "deployment": old,
        "lifecycle": policy,
        "readiness": ready,
        "before": before,
        "replacement": replacement,
        "stage": "planned",
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": "",
        "result": None,
    }
    ingress.save(config, r, "planned")
    return ingress.status(r)


def _confirm(config, r):
    replacement = r["replacement"]
    if _digest(_read(config)[0]) != replacement["next_sha256"]:
        raise AdminError("Replacement binding is unconfirmed; no write was repeated")
    value = ingress.current(
        config, {**r, "deployment": replacement["deployment"]}, allow_new_boot=True
    )
    state = ingress.worker(config, value)
    _drained(state)
    if (
        ingress.deployment.capture(config, r["server"], value["policy"]) != value
        or _digest(_read(config)[0]) != replacement["next_sha256"]
    ):
        raise AdminError("Replacement binding changed during confirmation")
    r["result"] = state
    ingress.save(config, r, "confirmed")
    return ingress.status(r)


def execute(config, r, action):
    """Write exactly once, or inspect/cancel a handoff without editing the binding."""
    replacement = r["replacement"]
    if action == "cancel":
        if r["stage"] not in {"planned", "applying"} or (
            _digest(_read(config)[0]) != replacement["prior_sha256"]
        ):
            raise AdminError("Cancellation requires the original active binding")
        _drained(
            ingress.worker(config, ingress.current(config, r, allow_new_boot=True))
        )
        ingress.save(config, r, "cancelled")
        return ingress.status(r)
    if action == "verify":
        if r["stage"] not in {"applying", "confirmed"}:
            raise AdminError("No attempted ingress handoff to verify")
        return _confirm(config, r)
    if action != "apply" or r["stage"] != "planned":
        raise AdminError("Ingress handoff was already attempted or is unsupported")
    ingress.require_fresh(r)
    ingress.operations_clear(config, r["server"], r["operation"])
    old, before, ready, selection, raw = _observe(
        config, r["server"], r["deployment"]["policy"]
    )
    if (old, before, ready, selection) != (
        r["deployment"],
        r["before"],
        r["readiness"],
        replacement,
    ):
        raise AdminError("Ingress handoff changed since planning")
    ingress.save(config, r, "applying")
    if (
        _digest(_read(config)[0]) != replacement["prior_sha256"]
        or _digest(_read(config, replacement=True)[0]) != replacement["next_sha256"]
    ):
        raise AdminError("Backup bindings changed before atomic replacement")
    path = _private_path(config.private, backups.TARGET_FILE)
    _write_private_text(path, config.private, raw.decode(), newline="")
    _sync_directory(config.private)
    return _confirm(config, r)

import errno
import json
from datetime import UTC, datetime, timedelta

import pytest

from omk.cli import main
from omk.deployment import ingress, ingress_rebind
from omk.owner import admin_backups as backups
from omk.owner.admin import AdminError
from tests.fixtures.unit.deployment.ingress_rebind import handoff, write_targets

__all__ = ["handoff"]


def plan(handoff):
    return ingress.plan(handoff.cfg, "dj2", "rebind", {})["operation"]


def test_cli_handoff_updates_only_the_binding_then_uses_the_regular_open_gate(
    handoff, capsys
):
    argv = ["admin", "--config", str(handoff.path), "ingress"]
    assert main([*argv, "plan", "--server", "dj2", "--state", "rebind"]) == 0
    operation = json.loads(capsys.readouterr().out)["operation"]
    assert handoff.active.read_bytes() == handoff.initial
    assert main([*argv, "apply", "--operation", operation]) == 0
    assert json.loads(capsys.readouterr().out)["stage"] == "confirmed"
    assert handoff.active.read_bytes() == handoff.draft.read_bytes() == handoff.proposed
    assert backups.target_for(handoff.cfg, "dj2") == handoff.new
    assert handoff.state.closed and handoff.state.writes == []
    opening = ingress.plan(handoff.cfg, "dj2", "open", {})["operation"]
    assert ingress.execute(handoff.cfg, opening, "apply")["stage"] == "confirmed"
    assert handoff.state.writes == ["open"]


@pytest.mark.parametrize(
    "fault", ["closed", "drain", "old", "new", "dns", "alias", "volume", "world"]
)
def test_handoff_refuses_ineligible_candidates_or_running_sources(handoff, fault):
    if fault == "closed":
        handoff.state.closed = False
    elif fault == "drain":
        handoff.state.sessions = 1
    elif fault == "old":
        handoff.state.old_running = True
    elif fault == "new":
        handoff.state.new_running = False
    elif fault == "dns":
        handoff.state.address = "172.17.0.5"
    elif fault == "alias":
        handoff.state.alias = None
    else:
        key, value = (
            ("data_volume", "world-old")
            if fault == "volume"
            else ("world", "elsewhere")
        )
        write_targets(
            handoff.cfg, {"dj2": {**handoff.new, key: value}}, replacement=True
        )
    with pytest.raises(AdminError):
        plan(handoff)
    assert (
        ingress.records(handoff.cfg) == []
        and handoff.active.read_bytes() == handoff.initial
    )
    assert handoff.state.writes == []


@pytest.mark.parametrize("drift", ["candidate", "proxy", "active", "draft", "clock"])
def test_handoff_preserves_the_active_file_if_a_planned_proof_changes(handoff, drift):
    operation = plan(handoff)
    if drift == "candidate":
        handoff.state.candidate_boot = "restarted"
    elif drift == "proxy":
        handoff.state.proxy_boot = "restarted"
    elif drift == "active":
        handoff.active.write_bytes(handoff.initial + b"# operator edit\n")
    elif drift == "draft":
        handoff.draft.write_bytes(handoff.proposed + b"# operator edit\n")
    else:
        record = ingress.read(handoff.cfg, operation)
        record["created_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        ingress.save(handoff.cfg, record, "planned")
    prior = handoff.active.read_bytes()
    with pytest.raises(AdminError):
        ingress.execute(handoff.cfg, operation, "apply")
    assert ingress.read(handoff.cfg, operation)["stage"] == "planned"
    assert handoff.active.read_bytes() == prior and handoff.state.writes == []


def test_lost_handoff_reply_is_verified_without_replacing_the_file_again(
    handoff, monkeypatch
):
    operation = plan(handoff)
    write = ingress_rebind._write_private_text
    attempts = []

    def lost(*a, **k):
        assert ingress.read(handoff.cfg, operation)["stage"] == "applying"
        attempts.append("replace")
        write(*a, **k)
        raise OSError("lost acknowledgement")

    monkeypatch.setattr(ingress_rebind, "_write_private_text", lost)
    with pytest.raises(OSError, match="lost"):
        ingress.execute(handoff.cfg, operation, "apply")
    with pytest.raises(AdminError, match="attempted"):
        ingress.execute(handoff.cfg, operation, "apply")
    with pytest.raises(AdminError, match="pending"):
        ingress.plan(handoff.cfg, "dj2", "open", {})
    assert handoff.active.read_bytes() == handoff.proposed
    assert ingress.execute(handoff.cfg, operation, "verify")["stage"] == "confirmed"
    assert attempts == ["replace"] and handoff.state.writes == []


def test_failed_write_keeps_prior_binding_and_allows_closed_cancellation(
    handoff, monkeypatch
):
    operation = plan(handoff)

    def no_space(*a, **k):
        raise OSError(errno.ENOSPC, "no room for temporary binding")

    monkeypatch.setattr(ingress_rebind, "_write_private_text", no_space)
    with pytest.raises(OSError) as error:
        ingress.execute(handoff.cfg, operation, "apply")
    assert error.value.errno == errno.ENOSPC
    with pytest.raises(AdminError, match="unconfirmed"):
        ingress.execute(handoff.cfg, operation, "verify")
    assert handoff.active.read_bytes() == handoff.initial
    assert ingress.execute(handoff.cfg, operation, "cancel")["stage"] == "cancelled"
    assert handoff.state.writes == []


def test_proposed_file_cannot_change_another_servers_target(handoff):
    handoff.cfg.servers["other"] = handoff.cfg.servers["dj2"].parent / "other"
    other = {
        **handoff.prior,
        "container": "other-container",
        "data_volume": "other-data",
        "store_volume": "other-store",
    }
    original = write_targets(handoff.cfg, {"dj2": handoff.prior, "other": other})
    write_targets(
        handoff.cfg,
        {"dj2": handoff.new, "other": {**other, "release": "changed"}},
        replacement=True,
    )
    with pytest.raises(AdminError, match="exactly the selected server"):
        plan(handoff)
    assert (
        handoff.active.read_bytes() == original and ingress.records(handoff.cfg) == []
    )

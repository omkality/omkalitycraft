import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from omk.owner.admin import _write_private
from scripts import tui_sandbox
from scripts.tui_sandbox import prepare


def test_prepare_refuses_existing_data_before_reading_or_downloading(
    tmp_path, monkeypatch
):
    root = tmp_path / "fixture"
    root.mkdir()
    marker = root / "valuable-file"
    marker.write_bytes(b"keep-this-state")
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *a, **k: pytest.fail("network opened")
    )
    with pytest.raises(ValueError, match="never overwrites"):
        prepare(root, tmp_path / "missing-source")
    assert list(root.iterdir()) == [marker]
    assert marker.read_bytes() == b"keep-this-state"


def test_persistent_fixture_stays_local_and_resource_bounded():
    root = Path(__file__).parents[3]
    value = yaml.safe_load(
        (root / "deploy/tui-lab/compose.yaml").read_text(encoding="utf-8")
    )
    services = value["services"]
    assert set(services) == {"alpha", "beta", "prometheus", "agent"}
    for service in services.values():
        assert service["restart"] == "unless-stopped"
        assert service["cpus"] <= 1
        assert "ALL" in service["cap_drop"]
        assert all(port.startswith("127.0.0.1:") for port in service.get("ports", []))
        assert all("docker.sock" not in mount for mount in service["volumes"])
    assert services["alpha"]["mem_limit"] == services["beta"]["mem_limit"] == "768m"
    assert services["alpha"]["volumes"][0] != services["beta"]["volumes"][0]


@pytest.mark.parametrize(
    ("beta_port", "confirmed", "expected_ports"),
    [(25621, True, [25611, 25621]), (25621, False, [25611]), (25577, True, [])],
)
def test_sandbox_stop_only_accepts_vanilla_saves_from_fixture_endpoints(
    tmp_path, monkeypatch, beta_port, confirmed, expected_ports
):
    root = tmp_path.resolve()
    (root / "fixture.json").write_text(
        json.dumps({"project": tui_sandbox.PROJECT, "fixture": True})
    )
    private = root / ".omk-admin"
    private.mkdir(mode=0o700)
    entries = ["schema=1"]
    for name, port in (("alpha", 25611), ("beta", beta_port)):
        file = f"rcon-{name}.json"
        _write_private(private / file, private, {"password": "fixture-password"})
        entries += [
            f"[servers.lab-{name}]",
            f'root="../{name}"',
            f"[servers.lab-{name}.recovery]",
            f"port={port}",
            f'credential_file="{file}"',
        ]
    (private / "operator.toml").write_text("\n".join(entries))
    send = Mock(return_value="Flushing completedSaved the world" if confirmed else "")
    compose = Mock()
    monkeypatch.setattr(tui_sandbox, "command", send)
    monkeypatch.setattr(tui_sandbox, "compose", compose)
    monkeypatch.setattr(sys, "argv", ["tui_sandbox.py", "stop", "--root", str(root)])
    if not expected_ports:
        with pytest.raises(ValueError, match="fixture endpoint"):
            tui_sandbox.main()
    elif not confirmed:
        with pytest.raises(RuntimeError, match="save not confirmed"):
            tui_sandbox.main()
    else:
        tui_sandbox.main()
    assert [call.args[0].port for call in send.call_args_list] == expected_ports
    assert all(call.args[2] == "save-all flush" for call in send.call_args_list)
    if len(expected_ports) == 2:
        compose.assert_called_once_with(root, "stop", "-t", "30")
    else:
        compose.assert_not_called()

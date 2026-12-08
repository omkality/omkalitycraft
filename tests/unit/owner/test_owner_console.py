from unittest.mock import Mock

import pytest

from omk.cli import main
from omk.labs.recovery.recovery_console import ConsoleConfig
from omk.owner.admin import _write_private
from omk.owner.panels import owner_console as console
from tests.fixtures.unit.owner.operator_commands import config


@pytest.mark.parametrize("action,text", console.COMMANDS.items())
def test_fixed_actions_use_private_transport_once(tmp_path, monkeypatch, action, text):
    _, path = config(tmp_path)
    monkeypatch.setattr(
        "omk.owner.admin_maintenance.credential",
        lambda *a: (ConsoleConfig(25577, "rcon.json"), "synthetic-private-password"),
    )
    command = Mock(return_value="Server response\nsecond line")
    monkeypatch.setattr("omk.labs.recovery.recovery_console.command", command)
    result = console.run(path, "dj2", action, confirmed=True)
    assert console.ConsoleResult.model_validate(result).ok
    assert command.call_count == 1 and command.call_args.args[2] == text
    assert result["effect"] == ("unknown" if action == "save" else "none")


def test_unconfirmed_save_or_unbound_server_does_not_touch_transport(
    tmp_path, monkeypatch
):
    _, path = config(tmp_path)
    command = Mock(side_effect=AssertionError("must not dispatch"))
    monkeypatch.setattr("omk.labs.recovery.recovery_console.command", command)
    assert console.run(path, "dj2", "save")["error"] == "invalid_configuration"
    assert console.run(path, "other", "players")["error"] == "invalid_configuration"
    command.assert_not_called()


def test_lost_save_reply_keeps_effect_unknown_without_retry(tmp_path, monkeypatch):
    _, path = config(tmp_path)
    monkeypatch.setattr(
        "omk.owner.admin_maintenance.credential",
        lambda *a: (ConsoleConfig(25577, "rcon.json"), "synthetic-private-password"),
    )
    command = Mock(side_effect=OSError("private details"))
    monkeypatch.setattr("omk.labs.recovery.recovery_console.command", command)
    result = console.run(path, "dj2", "save", confirmed=True)
    assert not result["ok"] and result["effect"] == "unknown"
    assert "private details" not in str(result) and command.call_count == 1


def test_terminal_controls_and_credential_echo_are_not_forwarded(tmp_path, monkeypatch):
    _, path = config(tmp_path)
    monkeypatch.setattr(
        "omk.owner.admin_maintenance.credential",
        lambda *a: (ConsoleConfig(25577, "rcon.json"), "synthetic-private-password"),
    )
    monkeypatch.setattr(
        "omk.labs.recovery.recovery_console.command",
        lambda *a: "hello\x1b[2J\u202eworld",
    )
    assert "\x1b" not in console.run(path, "dj2", "tps")["output"]
    monkeypatch.setattr(
        "omk.labs.recovery.recovery_console.command",
        lambda *a: "synthetic-private-password",
    )
    assert not console.run(path, "dj2", "tps")["ok"]


def test_real_cli_routes_without_overwriting_top_level_command(tmp_path, capsys):
    settings, path = config(tmp_path)
    _write_private(
        settings.private / "rcon.json",
        settings.private,
        {"password": "synthetic-private-password"},
    )
    assert (
        main(
            [
                "admin",
                "--config",
                str(path),
                "console",
                "--server",
                "dj2",
                "--command",
                "players",
            ]
        )
        == 1
    )
    result = console.ConsoleResult.model_validate_json(capsys.readouterr().out)
    assert result.command == "players" and result.server_id == "dj2"


def test_nickname_lookup_uses_current_players_in_offline_mode(tmp_path, monkeypatch):
    _, path = config(tmp_path, auth=False)
    monkeypatch.setattr(
        "omk.owner.admin_maintenance.credential", lambda *args: ("endpoint", "test")
    )
    command = Mock(
        return_value=(
            "There are 2/4 players online: "
            "zulu (11111111-1111-1111-1111-111111111111), "
            "Alpha_1 (22222222-2222-2222-2222-222222222222)"
        )
    )
    monkeypatch.setattr("omk.labs.recovery.recovery_console.command", command)
    result = console.ConsoleResult.model_validate(
        console.run(path, "dj2", "player-names")
    )
    assert result.ok and result.effect == "none"
    assert result.output == "Alpha_1\nzulu"
    command.assert_called_once_with("endpoint", "test", "list uuids")


def test_roster_keeps_registered_names_when_game_status_is_unavailable(
    tmp_path, monkeypatch
):
    _, path = config(tmp_path)
    monkeypatch.setattr(console, "_project_members", lambda _: ({"Bravo", "Alpha"}, {}))
    monkeypatch.setattr(
        "omk.owner.admin_maintenance.credential", lambda *args: ("endpoint", "test")
    )
    monkeypatch.setattr(
        "omk.labs.recovery.recovery_console.command",
        Mock(side_effect=OSError("game stopped")),
    )
    result = console.run(path, "dj2", "roster")
    assert result["ok"]
    assert result["output"].splitlines() == [
        "Не удалось проверить, кто в игре · DJ2",
        "",
        "Alpha             Статус недоступен",
        "Bravo             Статус недоступен",
    ]

import gzip
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock, call

from omk.cli import main
from omk.game import project_moderation as moderation
from omk.owner.admin import load_operator_config
from omk.owner.panels import owner_player_stats as stats
from omk.owner.panels.owner_presence import _events
from tests.fixtures.unit.game.project_moderation import UUID, project

__all__ = ["project"]


def test_last_connection_in_an_undated_dj2_rotation(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    rotation = logs / "latest-1.log.gz"
    with gzip.open(rotation, "wt", encoding="utf-8") as stream:
        stream.write(
            "[23:50:00] [Server thread/INFO] [net.minecraft.server.management.PlayerList]: "
            "FirstJoin[/127.0.0.1:12345] logged in with entity id 3 at (0, 64, 0)\n"
            "[00:01:00] [Server thread/INFO] [MinecraftServer]: Saving world\n"
            "[00:02:00] [Server thread/INFO] [MinecraftServer]: "
            "Bogus[/127.0.0.1:12345] logged in with entity id 3 at (0, 64, 0)\n"
        )
    after_midnight = datetime(2026, 12, 8, 0, 5, tzinfo=UTC)
    os.utime(rotation, (after_midnight.timestamp(), after_midnight.timestamp()))
    assert _events(tmp_path, {"firstjoin", "bogus"}, after_midnight) == {
        "firstjoin": datetime(2026, 12, 7, 23, 50, tzinfo=UTC)
    }


def test_stats_cli_reads_saved_time_and_active_and_past_moderation(
    project, capsys, monkeypatch
):
    assert moderation.run(
        project.path, "ban", "FirstJoin", duration="1d", reason="Спам", confirmed=True
    )["ok"]
    assert moderation.run(project.path, "unban", "FirstJoin")["ok"]
    assert moderation.run(
        project.path, "mute", "FirstJoin", duration="20m", reason="Флуд"
    )["ok"]
    project.online.clear()
    lookup = Mock(return_value=(UUID, "FirstJoin"))
    monkeypatch.setattr(
        stats, "_client", lambda _: SimpleNamespace(game_profile=lookup)
    )
    monkeypatch.setattr(stats, "credential", lambda _, server: (server, "private"))
    transport = Mock(return_value="There are 0/4 players online:")
    monkeypatch.setattr(stats, "command", transport)
    saved = Mock(
        return_value={"available": True, "ticks": 150_000, "active_millis": 3_662_000}
    )
    monkeypatch.setattr(stats, "saved_playtime", saved)
    assert (
        main(
            [
                "admin",
                "--config",
                str(project.path),
                "player-stats",
                "--server",
                "alpha",
                "--player",
                "firstjoin",
            ]
        )
        == 0
    )
    result = stats.Result.model_validate_json(capsys.readouterr().out)
    assert result.ok and result.player == "firstjoin" and result.server_id == "alpha"
    assert "Сейчас не в игре" in result.output
    assert "1 ч 01 мин 02 с" in result.output
    assert "Флуд" in result.output
    assert "Спам" in result.output and "Разбан" in result.output
    assert UUID not in result.output and "private" not in result.output
    lookup.assert_called_once_with("firstjoin")
    assert transport.call_args_list == [
        call("alpha", "private", "list uuids"),
        call("beta", "private", "list uuids"),
    ]
    assert saved.call_args.args[1:] == ("alpha", UUID)


def test_missing_stats_and_profile_are_distinct_from_zero(project, monkeypatch):
    lookup = Mock(return_value=(UUID, "FirstJoin"))
    monkeypatch.setattr(
        stats, "_client", lambda _: SimpleNamespace(game_profile=lookup)
    )
    monkeypatch.setattr(stats, "saved_playtime", lambda *_: {"available": False})
    first = stats.run(project.path, "alpha", "FirstJoin")
    assert first["ok"] and "Активное время появится после игры" in first["output"]
    assert "0 ч" not in first["output"]
    lookup.return_value = None
    missing = stats.run(project.path, "alpha", "FirstJoin")
    assert not missing["ok"] and missing["error"] == "profile_not_found"


def test_stats_finds_playing_and_last_seen_server_across_profiles(project, monkeypatch):
    conf = load_operator_config(project.path)
    for server, suffix, row in (
        ("alpha", "1", "[18:10:02] [Server thread/INFO] [minecraft/MinecraftServer]"),
        (
            "beta",
            "2",
            "[28Nov2025 21:45:06.041] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]",
        ),
    ):
        logs = conf.servers[server] / "logs"
        logs.mkdir(parents=True)
        with gzip.open(logs / f"2025-11-28-{suffix}.log.gz", "wt") as stream:
            stream.write(f"{row}: FirstJoin left the game\n")
    monkeypatch.setattr(
        stats,
        "_client",
        lambda _: SimpleNamespace(game_profile=lambda _: (UUID, "FirstJoin")),
    )
    monkeypatch.setattr(stats, "credential", lambda _, server: (server, "private"))
    monkeypatch.setattr(stats, "saved_playtime", lambda *_: {"available": False})
    roster = Mock(
        side_effect=[
            "There are 0/4 players online:",
            f"There are 1 of a max of 4 players online: FirstJoin ({UUID})",
            "There are 0/4 players online:",
            "There are 0/4 players online:",
        ]
    )
    monkeypatch.setattr(stats, "command", roster)
    online = stats.run(project.path, "alpha", "FirstJoin")
    assert online["ok"] and "Сейчас в игре · BETA" in online["output"]
    offline = stats.run(project.path, "alpha", "FirstJoin")
    assert (
        offline["ok"]
        and "Последний раз · BETA · 29.11.2025 00:45 МСК" in offline["output"]
    )

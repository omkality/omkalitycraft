"""Check the game, timer and in-flight TPS sample as one systemd dependency chain."""

from configparser import ConfigParser
from pathlib import Path

import pytest

UNITS = Path(__file__).resolve().parents[3] / "deploy/metrics"


def unit(name):
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    base, separator, _ = name.partition("@")
    template = base + "@" + Path(name).suffix if separator else name
    config.read(
        [UNITS / template, *sorted((UNITS / f"{name}.d").glob("*.conf"))],
        encoding="utf-8",
    )
    return config


@pytest.mark.parametrize(
    ("profile", "game"),
    [
        ("cte2", "omk-cte2-game.service"),
        ("horizon", "omk-horizon@horizon.service"),
        ("pumpkin", "omk-pumpkin@pumpkin.service"),
    ],
)
def test_console_polling_follows_only_its_game(profile, game):
    timer = f"omk-console-metrics@{profile}.timer"
    sample = f"omk-console-metrics@{profile}.service"
    game_unit, timer_unit, collector = map(unit, (game, timer, sample))

    assert game_unit["Unit"]["Wants"] == timer
    assert game_unit["Unit"]["Before"] == sample
    assert timer_unit["Unit"]["PartOf"] == game
    assert timer_unit.getboolean("Unit", "StopWhenUnneeded")
    assert collector["Unit"]["PartOf"].replace("%i", profile) == timer

    # Cancelling an in-flight oneshot sends SIGTERM. Failed measurements still fail.
    assert collector["Service"]["SuccessExitStatus"] == "SIGTERM"
    assert not collector["Service"]["ExecStart"].startswith("-")

    # A timer must neither pull in an offline game nor wait for a late boot service.
    assert "Install" not in timer_unit
    for dependency in ("Wants", "Requires", "BindsTo", "After"):
        assert dependency not in timer_unit["Unit"]
    assert timer_unit["Timer"]["OnActiveSec"] == "30s"
    assert timer_unit["Timer"]["OnUnitInactiveSec"] == "15s"
    assert "OnBootSec" not in timer_unit["Timer"]

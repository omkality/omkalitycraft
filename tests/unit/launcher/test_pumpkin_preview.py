import json

import pytest

from launcher.game import GameRunner
from launcher.pumpkin_preview import PREVIEW_MINIMUM, VANILLA_MAIN, check_preview
from launcher.releases import ReleaseError, read_release
from launcher.session import Session
from omk.distribution.publish import build_release
from tests.fixtures.unit.launcher.signed_install import repository

__all__ = ["repository"]


def test_preview_is_bound_to_loopback_and_launches_the_signed_vanilla_profile(
    repository, tmp_path
):
    _, files, original, public, key = repository
    loopback = "http://localhost:25668"
    check_preview(loopback, loopback, 25667)
    with pytest.raises(ValueError):
        check_preview(loopback, "https://example.test", 25667)
    with pytest.raises(ValueError):
        check_preview("http://127.0.0.1:25668", "http://127.0.0.1:25668", 25667)
    launch = {
        **original["manifest"]["launch"],
        "main_class": VANILLA_MAIN,
        "client_defaults": {
            "servers": [
                {
                    "id": "pumpkin",
                    "name": "Pumpkin",
                    "address": "game.example.test:25567",
                }
            ]
        },
    }
    arguments = {
        "version": "26.3-pumpkin.1",
        "minecraft": "26.3",
        "platform": original["manifest"]["platform"],
        "launch": launch,
        "key": key,
        "minimum_launcher_version": PREVIEW_MINIMUM,
        "generation": 1,
        "loader": "vanilla",
    }
    with pytest.raises(ReleaseError):
        build_release(files, pack_id="dj2", **arguments)
    envelope = build_release(files, pack_id="pumpkin", **arguments)
    release = read_release(json.dumps(envelope).encode(), public)
    release.require_launcher(PREVIEW_MINIMUM)
    session = Session(
        loopback,
        "fixture",
        "e70f0218352540b9ad5822196993cd01",
        "fixture",
        "game-token",
        "client-token",
    )
    runner = GameRunner(tmp_path, default_server=("127.0.0.1", 25667))
    with pytest.MonkeyPatch.context() as monkeypatch:
        require_launcher = type(release).require_launcher
        monkeypatch.setattr(
            type(release),
            "require_launcher",
            lambda self: require_launcher(self, PREVIEW_MINIMUM),
        )
        command = runner.command(release, files, session)
        live_command = GameRunner(tmp_path).command(release, files, session)
    assert VANILLA_MAIN in command
    assert command[-2:] == ["--quickPlayMultiplayer", "127.0.0.1:25667"]
    assert live_command[-2:] == ["--quickPlayMultiplayer", "game.example.test:25567"]
    assert (
        "-javaagent:"
        + str(files / launch["agent"])
        + "="
        + loopback
        + "/authlib-injector"
        in command
    )

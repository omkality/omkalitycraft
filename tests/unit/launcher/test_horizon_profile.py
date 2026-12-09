import io
import json
from types import SimpleNamespace

import pytest

from launcher import horizon_game
from launcher.releases import Release, ReleaseError
from launcher.session import Session


def _payload():
    return {
        "schema": 3,
        "pack_id": "horizon",
        "version": "nightly-fixture",
        "minecraft": "26.3",
        "platform": "windows-x64",
        "loader": "horizon",
        "minimum_launcher_version": "0.3.14.dev1",
        "generation": 1,
        "launch": {"server": "game.example.test:25575"},
        "files": [
            {"path": "horizon/" + name, "size": 1, "sha256": "0" * 64}
            for name in (
                "horizon-client.exe",
                "horizon-prepare.exe",
                "java/bin/java.exe",
                "research-lock.json",
                "version.json",
            )
        ],
    }


@pytest.mark.parametrize(
    "endpoint", ["https://untrusted.test", "abc", "abc:0", "abc:99999"]
)
def test_native_manifest_rejects_bad_multiplayer_address(endpoint):
    payload = _payload()
    payload["launch"]["server"] = endpoint
    with pytest.raises(ReleaseError):
        Release.parse(payload, {})


def test_native_manifest_requires_preparation_inputs():
    payload = _payload()
    assert Release.parse(payload, {}).launch["server"] == "game.example.test:25575"
    payload["files"].pop()
    with pytest.raises(ReleaseError):
        Release.parse(payload, {})


def test_horizon_gets_only_the_project_game_session():
    written = []

    class Pipe(io.BytesIO):
        def close(self):
            written.append(json.loads(self.getvalue()))
            super().close()

    session = Session(
        "https://auth.example.test",
        "account-name",
        "00000000-0000-0000-0000-000000000001",
        "PlayerName",
        "test-access-token",
        "test-client-token",
    )
    env = horizon_game.environment(
        {"HORIZON_SESSION_FILE": "other.json", "HORIZON_API_DISCOVERY": "untrusted"},
        session,
    )
    assert env == {
        "HORIZON_API_DISCOVERY": "https://auth.example.test/launcher/horizon/discovery"
    }
    horizon_game.write_session(SimpleNamespace(stdin=Pipe()), session)
    assert written == [
        {
            "name": "PlayerName",
            "uuid": session.player_uuid,
            "access_token": session.access_token,
            "user_type": "drasl",
        }
    ]

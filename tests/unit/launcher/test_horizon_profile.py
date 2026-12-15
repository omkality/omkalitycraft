import argparse
import io
import json
from types import SimpleNamespace

import pytest

from launcher import horizon_game
from launcher.horizon_profile import HORIZON_MACOS_MINIMUM, horizon_programs
from launcher.releases import Release, ReleaseError, read_release
from launcher.session import Session
from omk.distribution.release_cli import add_release_commands, prepare_release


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


@pytest.mark.parametrize("platform", ["windows-x64", "linux-x64", "macos-arm64"])
def test_native_manifest_is_published_by_the_common_release_command(tmp_path, platform):
    parser = argparse.ArgumentParser()
    add_release_commands(parser.add_subparsers(required=True))
    payload = _payload()
    payload["platform"] = platform
    if platform == "macos-arm64":
        payload["minimum_launcher_version"] = HORIZON_MACOS_MINIMUM
    files = tmp_path / "files"
    for row in payload["files"]:
        path = files / (
            row["path"]
            if platform == "windows-x64"
            else row["path"].removesuffix(".exe")
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    profile, keys, manifest = (
        tmp_path / name for name in ("profile.json", "keys.json", "manifest.json")
    )
    profile.write_text(json.dumps(payload["launch"]), encoding="utf-8")
    args = parser.parse_args(
        [
            "release",
            "pack",
            "--loader",
            "horizon",
            "--files",
            str(files),
            "--launch-profile",
            str(profile),
            "--private-key",
            str(tmp_path / "key.pem"),
            "--public-keys",
            str(keys),
            "--output",
            str(manifest),
            "--pack-id",
            "horizon",
            "--minecraft",
            payload["minecraft"],
            "--platform",
            payload["platform"],
            "--generation",
            "1",
            "--minimum-launcher-version",
            payload["minimum_launcher_version"],
            "--version",
            payload["version"],
        ]
    )
    assert prepare_release(args)["ok"]
    signed = read_release(manifest.read_bytes(), json.loads(keys.read_bytes()))
    assert signed.launch == payload["launch"]
    assert {file.path for file in signed.files if file.executable} == set(
        horizon_programs(platform)
    )
    if platform == "macos-arm64":
        with pytest.raises(ReleaseError, match="обновление"):
            signed.require_launcher("0.3.22")
        command = horizon_game.command(signed, files)
        assert command[0] == str(files / "horizon/horizon-client")
        assert command[-3:] == [
            "--server",
            "game.example.test:25575",
            "--session-stdin",
        ]


def test_horizon_mac_requires_supported_bootstrap_and_native_names():
    payload = _payload()
    payload["platform"] = "macos-arm64"
    payload["minimum_launcher_version"] = HORIZON_MACOS_MINIMUM
    with pytest.raises(ReleaseError):
        Release.parse(payload, {})
    for row in payload["files"]:
        row["path"] = row["path"].removesuffix(".exe")
    assert Release.parse(payload, {}).platform == "macos-arm64"
    payload["minimum_launcher_version"] = "0.3.22"
    with pytest.raises(ReleaseError):
        Release.parse(payload, {})
    payload["platform"] = "macos-x64"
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

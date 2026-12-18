import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path
from unittest.mock import Mock

import pytest

from omk.accounts import auth_state_browser
from omk.accounts.auth_config import configure, render_config
from omk.accounts.auth_restore_quarantine import quarantine
from omk.accounts.auth_state_archive import integrity, restore, snapshot
from omk.cli import main


def state(root):
    root.mkdir()
    with sqlite3.connect(root / "drasl.db") as db:
        db.execute("CREATE TABLE example (value TEXT)")
        db.execute("INSERT INTO example VALUES ('retained')")
    (root / "key.pkcs8").write_bytes(b"unit-fixture-private-key")
    (root / "skin").mkdir()
    (root / "skin" / "player.png").write_bytes(b"unit-fixture-texture")


@pytest.mark.parametrize("fail", [False, True])
def test_integrity_closes_connections_after_commit_and_rollback(
    tmp_path, monkeypatch, fail
):
    root = tmp_path / "offline-db"
    state(root)
    original = sqlite3.connect
    opened, trace = [], []

    class Connection(sqlite3.Connection):
        def execute(self, query, *args):
            if query == "PRAGMA integrity_check":
                super().execute("BEGIN")
                if fail:
                    raise sqlite3.OperationalError("controlled read failure")
            return super().execute(query, *args)

    def connect(*args, **kwargs):
        db = original(*args, factory=Connection, **kwargs)
        db.set_trace_callback(trace.append)
        opened.append(db)
        return db

    monkeypatch.setattr(sqlite3, "connect", connect)
    for _ in range(30):
        if fail:
            with pytest.raises(sqlite3.OperationalError, match="controlled"):
                integrity(root)
        else:
            integrity(root)
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            opened[-1].execute("SELECT 1")
    assert trace.count("ROLLBACK" if fail else "COMMIT") == 30


def test_offline_snapshot_restores_database_textures_and_key_to_new_target(tmp_path):
    original, target = tmp_path / "original", tmp_path / "restored"
    state(original)
    target.mkdir()
    archive = tmp_path / "state.tar"
    result = snapshot(original, archive)
    assert result["sqlite_integrity"]
    assert restore(target, archive)["quarantine_required"]
    with sqlite3.connect(target / "drasl.db") as db:
        assert db.execute("SELECT value FROM example").fetchall() == [("retained",)]
    assert (target / "key.pkcs8").read_bytes() == (original / "key.pkcs8").read_bytes()
    assert (target / "skin/player.png").read_bytes() == b"unit-fixture-texture"
    with pytest.raises(ValueError, match="empty"):
        restore(target, archive)
    with pytest.raises(ValueError, match="exists"):
        snapshot(original, archive)


def test_corrupt_snapshot_does_not_write_to_restore_target(tmp_path):
    source, target = tmp_path / "original", tmp_path / "restored"
    state(source)
    target.mkdir()
    archive = tmp_path / "state.tar"
    snapshot(source, archive)
    with archive.open("r+b") as file:
        file.seek(2000)
        file.write(b"corrupt")
    with pytest.raises(ValueError, match="digest"):
        restore(target, archive)
    assert list(target.iterdir()) == []


def test_snapshot_includes_committed_wal_rows(tmp_path):
    original, target = tmp_path / "original", tmp_path / "restored"
    state(original)
    target.mkdir()
    # No transaction is running. Keep a connection open solely to retain the WAL.
    db = sqlite3.connect(original / "drasl.db")
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("INSERT INTO example VALUES ('committed-in-wal')")
        db.commit()
        assert (original / "drasl.db-wal").stat().st_size > 0
        archive = tmp_path / "state.tar"
        snapshot(original, archive)
        restore(target, archive)
        with sqlite3.connect(target / "drasl.db") as copy:
            assert copy.execute("SELECT value FROM example").fetchall() == [
                ("retained",),
                ("committed-in-wal",),
            ]
    finally:
        db.close()


def test_offline_browser_adapter_revokes_every_cookie_without_touching_identity(
    tmp_path, monkeypatch
):
    path = tmp_path / "drasl.db"
    connect = sqlite3.connect
    with connect(path) as db:
        db.execute("CREATE TABLE users (uuid TEXT, browser_token TEXT, is_locked BOOL)")
        db.execute("INSERT INTO users VALUES ('owner', 'old-cookie', 0)")
        db.execute("INSERT INTO users VALUES ('player', 'other-cookie', 1)")
    monkeypatch.setattr(auth_state_browser.sqlite3, "connect", lambda _: connect(path))
    assert auth_state_browser.clear() == {"browser_credentials_revoked": 2}
    with connect(path) as db:
        assert db.execute("SELECT * FROM users").fetchall() == [
            ("owner", None, 0),
            ("player", None, 1),
        ]


@pytest.mark.parametrize(
    "kind", ["traversal", "absolute", "symlink", "hardlink", "duplicate", "backslash"]
)
def test_unsafe_members_rejected_even_with_matching_archive_digest(tmp_path, kind):
    archive = tmp_path / "state.tar"
    with tarfile.open(archive, "w") as tar:
        item = tarfile.TarInfo(
            {
                "traversal": "../escape",
                "absolute": "/escape",
                "backslash": "dir\\escape",
            }.get(kind, "entry")
        )
        item.size = 3
        if kind in {"symlink", "hardlink"}:
            item.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
            item.linkname = "../escape"
        tar.addfile(item, io.BytesIO(b"bad"))
        if kind == "duplicate":
            tar.addfile(item, io.BytesIO(b"bad"))
    archive.with_suffix(".json").write_text(
        json.dumps(
            {
                "schema": 1,
                "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                "files": {},
            }
        )
    )
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises(ValueError, match="Unsafe"):
        restore(target, archive)
    assert list(target.iterdir()) == []


def test_database_integrity_failure_never_publishes_snapshot(tmp_path):
    source = tmp_path / "source"
    state(source)
    (source / "drasl.db").write_bytes(b"not a SQLite database")
    archive = tmp_path / "state.tar"
    with pytest.raises(sqlite3.DatabaseError):
        snapshot(source, archive)
    assert not archive.exists()


@pytest.mark.parametrize(
    "env",
    [
        {"OMK_AUTH_URL": "http://example.org"},
        {"OMK_AUTH_URL": "https://owner:secret@example.org"},
        {"OMK_AUTH_ADMIN": "bad admin"},
        {"OMK_AUTH_INTERNAL_PORT": "80"},
        {"OMK_AUTH_MIN_PASSWORD_LENGTH": "7"},
        {"OMK_AUTH_TOKEN_EXPIRE_SECONDS": "0"},
        {"OMK_AUTH_TOKEN_STALE_SECONDS": "2592000"},
    ],
)
def test_invalid_auth_environment_is_rejected(env):
    with pytest.raises(ValueError):
        render_config(env)


@pytest.mark.parametrize(
    ("setting", "valid"),
    [
        ("OMK_AUTH_INTERNAL_PORT", "25585"),
        ("OMK_AUTH_TOKEN_EXPIRE_SECONDS", "2592000"),
        ("OMK_AUTH_TOKEN_STALE_SECONDS", "86400"),
        ("OMK_AUTH_MIN_PASSWORD_LENGTH", "8"),
    ],
)
@pytest.mark.parametrize(
    "variant",
    [
        "underscore",
        "sign",
        "unicode",
        "padding",
        "empty",
        "unbounded",
        "private-marker",
        "integer",
        "none",
    ],
)
def test_auth_numeric_environment_requires_bounded_ascii_decimal(
    setting, valid, variant
):
    render_config({setting: valid})
    raw = {
        "underscore": valid[:-1] + "_" + valid[-1],
        "sign": "+" + valid,
        "unicode": valid.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")),
        "padding": " " + valid + " ",
        "empty": "",
        "unbounded": valid.rjust(9, "0"),
        "private-marker": "auth-config-private-marker",
        "integer": int(valid),
        "none": None,
    }[variant]
    with pytest.raises(ValueError, match="^Invalid " + setting + "$") as caught:
        render_config({setting: raw})
    assert caught.value.__context__ is None


@pytest.mark.parametrize("existing", [False, True])
def test_bad_auth_number_never_reaches_cli_output_or_config(tmp_path, existing):
    marker = "auth-config-private-marker"
    root = Path(__file__).resolve().parents[3]
    output = tmp_path / "auth.toml"
    environment = {
        key: os.environ[key]
        for key in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP")
        if key in os.environ
    }
    previous = b"existing owner configuration\n"
    if existing:
        output.write_bytes(previous)
    environment.update(
        PYTHONPATH=str(root), PYTHONIOENCODING="utf-8", OMK_AUTH_INTERNAL_PORT=marker
    )
    result = subprocess.run(
        [sys.executable, "-m", "omk", "auth", "configure", "--output", str(output)],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert result.returncode == 1
    assert marker not in result.stdout + result.stderr
    assert "Invalid OMK_AUTH_INTERNAL_PORT" in result.stderr
    if existing:
        assert output.read_bytes() == previous
    else:
        assert not output.exists()


def test_auth_configure_does_not_depend_on_launcher_architecture(tmp_path, monkeypatch):
    monkeypatch.setattr("launcher.install.platform.machine", lambda: "")
    monkeypatch.setenv("OMK_AUTH_INTERNAL_PORT", "invalid")
    output = tmp_path / "auth.toml"
    with pytest.raises(ValueError, match=r"^Invalid OMK_AUTH_INTERNAL_PORT$"):
        main(["auth", "configure", "--output", str(output)])
    assert not output.exists()


def test_bad_auth_number_preserves_existing_configuration(tmp_path, monkeypatch):
    output = tmp_path / "auth.toml"
    output.write_bytes(b"existing owner configuration\n")
    monkeypatch.setenv("OMK_AUTH_TOKEN_EXPIRE_SECONDS", "auth-config-private-marker")
    with pytest.raises(ValueError, match=r"^Invalid OMK_AUTH_TOKEN_EXPIRE_SECONDS$"):
        configure(output)
    assert output.read_bytes() == b"existing owner configuration\n"


def test_auth_example_matches_generator_defaults_and_requires_explicit_config():
    example = Path(__file__).resolve().parents[3] / "deploy/auth/example.env"
    environment = dict(
        line.split("=", 1)
        for line in example.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    assert "OMK_AUTH_CONFIG" not in environment
    assert render_config(environment) == render_config({})


def test_generated_config_has_expiry_invites_and_no_overwrite(tmp_path, monkeypatch):
    monkeypatch.setenv("OMK_AUTH_URL", "https://auth.example.org")
    monkeypatch.setenv("OMK_AUTH_INTERNAL_PORT", "25443")
    output = tmp_path / "auth.toml"
    configure(output)
    doc = tomllib.loads(output.read_text())
    assert doc["BaseURL"] == "https://auth.example.org"
    assert doc["ListenAddress"] == "0.0.0.0:25443"
    assert doc["TokenExpireSec"] == 2592000
    assert doc["StateDirectory"] == "/var/lib/drasl"
    assert doc["RegistrationUsernamePassword"]["CreateNewPlayer"]["RequireInvite"]
    with pytest.raises(FileExistsError):
        configure(output)


def test_quarantine_rotates_owner_last_and_keeps_other_accounts_locked():
    client = Mock()
    client.user.return_value = {
        "uuid": "owner",
        "username": "owner",
        "isAdmin": True,
        "isLocked": False,
    }
    client.login.return_value = {"apiToken": "new-owner-token"}
    client.request.side_effect = [
        {},
        [{"uuid": "owner"}, {"uuid": "player"}],
        {"isLocked": True},
        [{"code": "stale-invite"}],
        None,
    ]
    assert (
        quarantine(client, "old-owner-token", "new-owner-password")[
            "credentials_rotated"
        ]
        == 2
    )
    calls = client.request.call_args_list
    assert calls[2].args[2]["isLocked"] is True
    assert calls[2].args[2]["resetMinecraftToken"] is True
    assert calls[4].args[0] == "DELETE"
    client.update_user.assert_called_once_with(
        "old-owner-token",
        {
            "password": "new-owner-password",
            "resetApiToken": True,
            "resetMinecraftToken": True,
        },
    )


def test_quarantine_failure_does_not_rotate_owner_or_claim_success():
    client = Mock()
    client.user.return_value = {"uuid": "owner", "isAdmin": True, "isLocked": False}
    client.request.side_effect = [
        {},
        [{"uuid": "owner"}, {"uuid": "player"}],
        {"isLocked": False},
    ]
    with pytest.raises(ValueError, match="lock"):
        quarantine(client, "old-token", "new-password")
    client.update_user.assert_not_called()

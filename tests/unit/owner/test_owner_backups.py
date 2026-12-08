from types import SimpleNamespace
from zipfile import ZipFile

from omk.owner.panels import owner_backups


def test_native_backup_returns_only_the_new_complete_world(tmp_path, monkeypatch):
    backups = tmp_path / "simplebackups"
    backups.mkdir()
    private = tmp_path / ".omk-admin"
    private.mkdir(mode=0o700)
    incomplete = backups / "world_incomplete.zip"
    incomplete.write_bytes(b"unfinished archive")
    old = backups / "world_previous.zip"
    new = backups / "world_new.zip"

    def write_world(path):
        with ZipFile(path, "w") as archive:
            archive.writestr("world/level.dat", b"fixture")

    write_world(old)
    config = SimpleNamespace(
        private=private, servers={"cte2": tmp_path}, game_consoles={"cte2": object()}
    )
    commands = []

    def command(endpoint, password, text, **_):
        commands.append(text)
        write_world(new)
        return "Backup started"

    monkeypatch.setattr(owner_backups, "operations_clear", lambda *_: None)
    monkeypatch.setattr(owner_backups, "command", command)
    monkeypatch.setattr(
        "omk.owner.panels.owner_console.game_credential", lambda *_: (None, None)
    )
    assert owner_backups.create(config, "cte2").path == str(new)
    assert commands == ["simplebackups backup start"]
    assert {row.path for row in owner_backups.inventory(config, "cte2")} == {
        str(old),
        str(new),
    }

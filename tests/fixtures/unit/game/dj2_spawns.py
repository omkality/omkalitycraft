"""Synthetic server files with the reviewed DJ2 category layout."""

import hashlib

import pytest

from omk.game.policies import dj2_spawns


def spawn_config(cap=70, newline=b"\n"):
    """Build the expected settings independently of the staging implementation."""
    toggle = b"false" if cap == 70 else b"true"
    return newline.join(
        [
            b"general {",
            b"    entities {",
            b'        "unrelated" {',
            b'            I:"[2] Monster Cap"=352',
            b"        }",
            b'        "spawn caps" {',
            b'            # I:"[2] Monster Cap"=70',
            b'            B:"[1] Spawn Caps Toggle"=' + toggle,
            b'            I:"[2] Monster Cap"=' + str(cap).encode() + b"  ",
            b'            I:"[3] Creature Cap"=10',
            b'            I:"[4] Ambient Cap"=15',
            b'            I:"[5] Water Creature Cap"=5',
            b"        }",
            b"    }",
            b"}",
            b"# end",
        ]
    )


@pytest.fixture
def staged_dj2(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "staging"
    (root / "mods").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "server.properties").write_bytes(b"spawn-monsters=true\n")
    jar = root / "mods" / dj2_spawns.JAR
    jar.write_bytes(b"controlled server artifact")
    monkeypatch.setattr(
        dj2_spawns, "JAR_SHA256", hashlib.sha256(jar.read_bytes()).hexdigest()
    )
    monkeypatch.delenv(dj2_spawns.ENV, raising=False)
    (root / "config" / dj2_spawns.GENERAL).write_bytes(
        b' B:"Master Switch: Tweaks"=true\r\n'
    )
    (root / "config" / dj2_spawns.TWEAKS).write_bytes(spawn_config())
    return root

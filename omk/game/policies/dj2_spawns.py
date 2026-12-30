"""Prepare the natural monster cap on an offline DJ2 2.23.4 server copy."""

import argparse
import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ENV = "OMK_DJ2_MONSTER_CAP"
JAR = "UniversalTweaks-1.12.2-1.20.0.jar"
JAR_SHA256 = "0b94bea35ce762c1f9066695ddafea0091afc7696bdc310f77b5d2fa7139a13c"
GENERAL = "Universal Tweaks - General.cfg"
TWEAKS = "Universal Tweaks - Tweaks.cfg"
CAPS = {b"70", b"140", b"170", b"210"}
TOGGLE = b'B:"[1] Spawn Caps Toggle"'
MONSTER = b'I:"[2] Monster Cap"'
# UT installs all four EnumCreatureType limits together. Never activate a
# dormant, unrelated override when enabling the monster cap.
ALLOWED = {
    TOGGLE: {b"true", b"false"},
    MONSTER: CAPS,
    b'I:"[3] Creature Cap"': {b"10"},
    b'I:"[4] Ambient Cap"': {b"15"},
    b'I:"[5] Water Creature Cap"': {b"5"},
}


def _file(path: Path, maximum: int) -> bytes:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or not 0 < info.st_size <= maximum
    ):
        raise ValueError(f"Expected a single regular server file: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) != info.st_size:
        raise ValueError("File changed during server preparation")
    return raw


def _settings(raw: bytes, cap: bytes) -> tuple[bytes, int]:
    lines = raw.splitlines(keepends=True)
    sections: list[bytes] = []
    found = False
    values = {}
    replacements = {TOGGLE: b"false" if cap == b"70" else b"true", MONSTER: cap}
    for i, line in enumerate(lines):
        entry = line.strip()
        if not entry or entry.startswith(b"#"):
            continue
        if entry.endswith(b"{"):
            if b'"spawn caps"' in sections:
                raise ValueError("Nested spawn caps category")
            name = entry[:-1].strip()
            if name == b'"spawn caps"':
                if found or sections != [b"general", b"entities"]:
                    raise ValueError("Unexpected or duplicate spawn caps category")
                found = True
            sections.append(name)
        elif entry == b"}":
            if not sections:
                raise ValueError("Unmatched category terminator")
            sections.pop()
        elif b'"spawn caps"' in sections:
            key, _, value = entry.partition(b"=")
            if key in values or value not in ALLOWED.get(key, ()):
                raise ValueError("Unexpected spawn cap value or duplicate key")
            values[key] = value
            if key in replacements:
                lines[i] = line.replace(entry, key + b"=" + replacements[key])
    if sections or values.keys() != ALLOWED.keys():
        raise ValueError("Missing or incomplete spawn caps category")
    previous = int(values[MONSTER]) if values[TOGGLE] == b"true" else 70
    return b"".join(lines), previous


def _write(path: Path, data: bytes) -> None:
    info = path.stat()
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            staged = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            if hasattr(os, "chown"):
                os.chown(staged, info.st_uid, info.st_gid)
                staged.chmod(stat.S_IMODE(info.st_mode))
        staged.replace(path)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def configure_spawns(root: Path, *, apply: bool = False) -> dict:
    """Review a stopped server and optionally replace only the two managed values."""
    cap = os.environ.get(ENV, "170").encode()
    if cap not in CAPS:
        raise ValueError(f"{ENV} must be 70, 140, 170 or 210")
    for folder in (root, root / "mods", root / "config"):
        if not folder.is_dir() or folder.resolve() != folder.absolute():
            raise ValueError("Expected unlinked server directories")
    if not stat.S_ISREG((root / "server.properties").lstat().st_mode):
        raise ValueError("Expected a dedicated server copy")
    jar = root / "mods" / JAR
    if list(jar.parent.glob("UniversalTweaks-*.jar")) != [jar]:
        raise ValueError("Expected one reviewed Universal Tweaks artifact")
    if hashlib.sha256(_file(jar, 32 * 1024**2)).hexdigest() != JAR_SHA256:
        raise ValueError("Unreviewed Universal Tweaks artifact")
    general = _file(root / "config" / GENERAL, 1024**2)
    if re.findall(rb'(?m)^[ \t]*B:"Master Switch: Tweaks"=([^\r\n]*)', general) != [
        b"true"
    ]:
        raise ValueError("Universal Tweaks must have Tweaks enabled")
    path = root / "config" / TWEAKS
    original = _file(path, 1024**2)
    updated, previous = _settings(original, cap)
    changed = updated != original
    if changed and apply:
        _write(path, updated)
    return {
        "previous_monster_cap": previous,
        "monster_cap": int(cap),
        "change_required": changed,
        "writes": changed and apply,
    }


def add_options(parser: argparse.ArgumentParser) -> None:
    """Expose the same offline options to the installed CLI and standalone helper."""
    parser.add_argument("--server-directory", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="Update the stopped copy")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    add_options(cli)
    args = cli.parse_args()
    print(json.dumps(configure_spawns(args.server_directory, apply=args.apply)))

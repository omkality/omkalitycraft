"""Keep DJ2's local AE2 terminal search preference across signed file repairs."""

import hashlib
import re
from pathlib import Path

from launcher.files import atomic_write
from launcher.releases import Artifact

_PATH = "config/AppliedEnergistics2/AppliedEnergistics2.cfg"
_LIMIT = 256 * 1024
_MODES = tuple(
    prefix + mode + suffix
    for prefix in (b"", b"JEI_")
    for mode in (b"AUTOSEARCH", b"MANUAL_SEARCH")
    for suffix in (b"", b"_KEEP")
)
_CLIENT = re.compile(rb"(?m)^[ \t]*client[ \t]*\{[ \t]*\r?$")
_END = re.compile(rb"(?m)^[ \t]*\}[ \t]*\r?$")
_SETTING = re.compile(rb"(?m)^[ \t]*S:SEARCH_MODE=([A-Z_]+)[ \t]*\r?$")


def _read(path: Path) -> bytes:
    if not path.is_file() or path.is_symlink():
        return b""
    with path.open("rb") as stream:
        data = stream.read(_LIMIT + 1)
    return data if len(data) <= _LIMIT else b""


def _setting(data: bytes) -> re.Match[bytes] | None:
    client = _CLIENT.search(data)
    if not client or _CLIENT.search(data, client.end()):
        return None
    end = _END.search(data, client.end())
    if not end or data.count(b"S:SEARCH_MODE") != 1:
        return None
    match = _SETTING.search(data, client.end(), end.start())
    return match if match and match[1] in _MODES else None


def is_search_config(pack_id: str, file: Artifact) -> bool:
    """Limit the preference to one non-executable managed DJ2 config."""
    return pack_id == "dj2" and file.path == _PATH and not file.executable


def matches_template(path: Path, file: Artifact) -> bool:
    """Require the signed bytes modulo the one enum and Forge's platform newlines."""
    data = _read(path)
    match = _setting(data)
    if not match:
        return False
    # The signed default can change between generations. Never trust a local baseline.
    before, after = data[: match.start(1)], data[match.end(1) :]
    for mode in _MODES:
        lf = (before + mode + after).replace(b"\r\n", b"\n")
        for candidate in (lf, lf.replace(b"\n", b"\r\n")):
            if (
                len(candidate) == file.size
                and hashlib.sha256(candidate).hexdigest() == file.sha256
            ):
                return True
    return False


def preserve_search_mode(destination: Path, verified: Path) -> None:
    """Overlay only the current enum on verified staging bytes before atomic install."""
    old = _setting(_read(destination))
    if not old:
        return
    template = _read(verified)
    new = _setting(template)
    if new and new[1] != old[1]:
        atomic_write(
            verified, template[: new.start(1)] + old[1] + template[new.end(1) :]
        )

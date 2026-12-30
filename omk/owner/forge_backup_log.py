"""Bound Forge log evidence to the single request issued by the backup job."""

import os
import re
import sys
import time

from omk.labs.recovery.recovery_console import BACKUP_CHAT
from omk.shared.fs import regular


def cursor(root):
    """Capture the current regular game log without reading its history."""
    path = root / "logs/latest.log"
    try:
        if regular(path, root):
            return path.stat()
    except OSError:
        pass
    return None


def appended(root, before):
    """Read at most 256 KiB from the original log starting at a line boundary."""
    current = cursor(root)
    if current is None or not os.path.samestat(before, current):
        return None
    length = current.st_size - before.st_size
    if not 0 <= length <= 256 * 1024:
        return None
    with (root / "logs/latest.log").open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            return None
        if before.st_size:
            stream.seek(before.st_size - 1)
            if stream.read(1) != b"\n":
                return None
        return stream.read(length)


def _notice_logged(root, before, message):
    # Forge 1.12 can return the same empty string for a cancelled /say
    # and a successful broadcast. Only look at new server log lines.
    if before is None:
        return False
    expected = re.compile(
        r"^\[[^\r\n\]]{1,40}\] \[(?:RCON Client #\d+|Server thread)/INFO\] "
        r"\[(?:net\.minecraft\.server\.(?:dedicated\.DedicatedServer|MinecraftServer)/?|minecraft/DedicatedServer)\]: "
        r"\[Rcon\] " + re.escape(message) + r"\r?\n",
        re.MULTILINE,
    )
    for _ in range(10):
        data = appended(root, before)
        if data is None:
            return False
        lines = data.decode("utf-8", "replace")
        if expected.search(re.sub("§[0-9a-fk-orA-FK-OR]", "", lines)):
            return True
        time.sleep(0.05)
    return False


def notify_forge(send, state, root):
    """Send one backup notice and report server evidence separately from the save."""
    before = cursor(root)
    text = BACKUP_CHAT[state]
    try:
        send(text)
    except (RuntimeError, OSError, ValueError) as error:
        # Never log a private console response or resend an ambiguous broadcast.
        print(
            f"Backup notice {state} transport error ({type(error).__name__})",
            file=sys.stderr,
        )
    try:
        if _notice_logged(root, before, text.removeprefix("say ")):
            print(f"Forge broadcast confirmed: {state}")
            return
    except OSError, ValueError:
        pass
    print(f"Backup notice {state} unconfirmed", file=sys.stderr)

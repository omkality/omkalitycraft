"""Run the owner SSH terminal and its file/clipboard companion on macOS."""

import asyncio
import base64
import hashlib
import json
import os
import re
import signal
import sys
import tempfile
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

PROFILE = Path.home() / ".ssh/omkalitycraft_vps.conf"
HOME = Path.home() / "Library/Application Support/OmkalityCraft/Owner"
STREAM = ".local/bin/omk-tui-owner-stream"
SSH = (
    "/usr/bin/ssh",
    "-F",
    str(PROFILE),
    "-o",
    "ClearAllForwardings=yes",
    "-o",
    "ForwardAgent=no",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "ConnectTimeout=8",
)
CHANNEL = (
    *SSH,
    "-o",
    "BatchMode=yes",
    "-o",
    "ServerAliveInterval=10",
    "-o",
    "ServerAliveCountMax=2",
    "-T",
    "omkalitycraft-vps",
    STREAM,
)
HEADER = re.compile(
    rb"OMK-FILE ([A-Za-z0-9][A-Za-z0-9._-]{0,127}) ([0-9]{1,19})(?: ([a-f0-9]{64}))?\n"
)
CRASH_LIMIT = 96 * 1024
LINE_LIMIT = 132_000
CHUNK = 256 * 1024
PICK = (
    'POSIX path of (choose folder with prompt "Выбери папку для файла OmkalityCraft")'
)


class Corrupt(Exception):
    """The backup was rejected by the broker or failed the local integrity check."""


def private(path: Path) -> Path:
    """Require an owner-only local directory with no redirection at the leaf."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("Нужна личная папка владельца с правами 700.")
    return path


@asynccontextmanager
async def child(*args: str, **kwargs) -> AsyncGenerator[asyncio.subprocess.Process]:
    """Always reap the picker, clipboard helper or SSH child on cancellation."""
    proc = await asyncio.create_subprocess_exec(*args, **kwargs)
    try:
        yield proc
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.communicate()


def decoded(encoded: bytes, limit: int) -> bytes:
    """Reject malformed or oversized fields before invoking local programs."""
    if len(encoded) > 4 * ((limit + 2) // 3):
        raise ValueError
    data = base64.b64decode(encoded, validate=True)
    if not data or len(data) > limit or base64.b64encode(data) != encoded:
        raise ValueError
    return data


def clipboard(line: bytes) -> bytes:
    """Accept an invitation or absolute ZIP path, never a command or escape sequence."""
    kind, _, payload = line.partition(b" ")
    if kind == b"CLIP":
        data = decoded(payload, 128)
        if re.fullmatch(rb"[A-Za-z0-9_-]+", data):
            return data
    elif kind == b"CLIP_PATH":
        data = decoded(payload, 512)
        if re.fullmatch(rb"/[A-Za-z0-9._/-]+\.zip", data) and not re.search(
            rb"/\.\.?/", data
        ):
            return data
    raise ValueError


def report(home: Path, line: bytes) -> None:
    """Save only validated reset logs and owner report events under fixed names."""
    if line.startswith(b"CRASH "):
        _, ticket, encoded = line.split(b" ", 2)
        data = decoded(encoded, CRASH_LIMIT)
        if not re.fullmatch(rb"[a-f0-9]{32}", ticket) or not isinstance(
            json.loads(data), dict
        ):
            raise ValueError
        path = private(home / "CrashReports") / f"client-crash-{ticket.decode()}.json"
    else:
        data = decoded(line, 8192)
        if not data.startswith(b"OmkalityCraft | World reset |"):
            raise ValueError
        path = home / "OmkalityCraft-Wipe.log"
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as out:
        out.write(data)
        out.close()
        os.replace(out.name, path)


def request(line: bytes) -> tuple[str, str, bool]:
    """Validate the entire wire request before passing any field to SSH."""
    match = re.fullmatch(rb"DOWNLOAD ([a-f0-9]{32}) ([A-Za-z0-9+/]+={0,2})", line)
    if not match:
        raise ValueError
    tag, payload = match.groups()
    selection = json.loads(decoded(payload, 3900))
    match selection:
        case ["backup", str(), str()]:
            backup = True
        case ["report", str()]:
            backup = False
        case _:
            raise ValueError
    return tag.decode(), payload.decode(), backup


def file_info(header: bytes, backup: bool) -> tuple[str, int, bytes | None]:
    """Accept only the requested file type, a bounded size and a backup checksum."""
    if header == b"OMK-ERROR backup_integrity\n":
        raise Corrupt
    row = HEADER.fullmatch(header)
    if row is None:
        raise ValueError
    name, size, digest = row.groups()
    if not name.lower().endswith(b".zip" if backup else b".json"):
        raise ValueError
    if not 0 < int(size) <= (2**63 - 1 if backup else 128 * 1024):
        raise ValueError
    if backup and digest is None:
        raise Corrupt
    return name.decode(), int(size), digest


def publish(temp: Path, path: Path) -> Path:
    """Link the complete file into place without replacing an earlier selection."""
    try:
        os.link(temp, path)
    except FileExistsError:
        path = path.with_stem(f"{path.stem}-{uuid4().hex[:8]}")
        os.link(temp, path)
    return path


async def receive(
    proc,
    folder: Path,
    backup: bool,
    update: Callable[[str], None],
    *,
    start=900,
    idle=30,
) -> Path:
    """Wait for EOF and a successful exit, then check the bytes read back from disk."""
    reader = proc.stdout
    async with asyncio.timeout(start):
        name, total, digest = file_info(await reader.readline(), backup)
    with tempfile.NamedTemporaryFile(
        dir=folder, prefix=".omk-", suffix=".part", delete_on_close=False
    ) as out:
        count = 0
        while count < total:
            async with asyncio.timeout(idle):
                buf = await reader.read(min(CHUNK, total - count))
            if not buf:
                raise EOFError
            out.write(buf)
            count += len(buf)
            update(f"copying {count} {total}")
        async with asyncio.timeout(idle):
            if await reader.read(1) or await proc.wait() != 0:
                raise OSError("Передача не подтверждена.")
        out.flush()
        os.fsync(out.fileno())
        out.seek(0)
        if digest:
            actual = await asyncio.to_thread(hashlib.file_digest, out.file, "sha256")
            if actual.hexdigest().encode() != digest:
                raise Corrupt
        elif not isinstance(json.load(out), dict):
            raise ValueError
        out.close()
        return publish(Path(out.name), folder / name)


async def choose() -> Path | None:
    """Ask the local owner for a destination in the system folder picker."""
    async with child(
        "/usr/bin/osascript",
        "-e",
        PICK,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    ) as dialog:
        async with asyncio.timeout(900):
            raw, _ = await dialog.communicate()
        if dialog.returncode:
            return None
        folder = Path(os.fsdecode(raw.removesuffix(b"\n")))
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError
        return folder


async def download(payload: str, backup: bool, update: Callable[[str], None]) -> None:
    """Report each stage of the selected transfer, without retrying an operation."""
    try:
        update("choosing")
        folder = await choose()
        if folder is None:
            update("cancelled")
            return
        update("opening")
        options = ("--checksum",) if backup else ()
        async with child(
            *CHANNEL,
            payload,
            *options,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        ) as proc:
            await receive(proc, folder, backup, update)
        update("done")
    except Corrupt:
        update("corrupt")
    except TimeoutError:
        update("timeout")
    except OSError, ValueError, EOFError, RecursionError:
        update("error")


class Companion:
    """Keep feedback and the UI responsive while one background download runs."""

    def __init__(self, home: Path):
        self.home = home
        self.job = None
        self.latest = None
        self.sequence = 0
        self.failed = False

    async def event(self, line: bytes) -> None:
        """Handle an owner-stream line without interpreting arbitrary shell text."""
        if line.startswith((b"CLIP ", b"CLIP_PATH ")):
            data = clipboard(line)
            async with child(
                "/usr/bin/pbcopy",
                stdin=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            ) as pb:
                async with asyncio.timeout(5):
                    await pb.communicate(data)
                if pb.returncode:
                    raise OSError
        elif line.startswith(b"DOWNLOAD "):
            ticket, payload, backup = request(line)

            def update(status):
                self.latest = (ticket, status)

            if self.job and not self.job.done():
                update("busy")
            else:
                self.job = asyncio.create_task(download(payload, backup, update))
        elif line:
            report(self.home, line)

    async def listen(self, proc) -> None:
        """Use the server's one-second heartbeat to return current progress."""
        while True:
            async with asyncio.timeout(30):
                raw = await proc.stdout.readline()
            if not raw:
                return
            if not raw.endswith(b"\n"):
                raise EOFError
            try:
                await self.event(raw[:-1])
            except ValueError, RecursionError, OSError:
                self.failed = True
            if self.latest:
                tag, status = self.latest
                self.sequence += 1
                proc.stdin.write(f"{tag} {self.sequence} {status}\n".encode())
                async with asyncio.timeout(5):
                    await proc.stdin.drain()
                if status.split()[0] not in (
                    "choosing",
                    "opening",
                    "copying",
                ) and self.latest == (tag, status):
                    self.latest = None

    async def run(self) -> None:
        """Reconnect the event stream only. Never replay a previous action."""
        try:
            while True:
                try:
                    async with child(
                        *CHANNEL,
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        limit=LINE_LIMIT,
                    ) as proc:
                        await self.listen(proc)
                except EOFError, ValueError, OSError:
                    self.failed = True
                await asyncio.sleep(3)
        finally:
            if self.job:
                self.job.cancel()
                with suppress(asyncio.CancelledError):
                    await self.job


async def terminal() -> int:
    """Keep the original interactive SSH invocation as the foreground process."""
    if sys.platform != "darwin":
        raise SystemExit("Для этого режима требуется macOS.")
    os.umask(0o077)
    private(PROFILE.parent)
    if (
        PROFILE.is_symlink()
        or not PROFILE.is_file()
        or PROFILE.stat().st_uid != os.getuid()
        or PROFILE.stat().st_mode & 0o077
    ):
        raise PermissionError("Проверьте владельца и права профиля SSH.")
    agent = Companion(private(HOME))
    with (HOME / ".lock").open("a") as lock:
        try:
            os.lockf(lock.fileno(), os.F_TLOCK, 1)
        except OSError:
            raise SystemExit("Терминал владельца уже открыт.") from None
        for sig in (signal.SIGHUP, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(
                sig, asyncio.current_task().cancel
            )
        async with child(
            *SSH,
            "-tt",
            "omkalitycraft-vps",
            ".local/bin/omk-tui-vps-invites",
            env={**os.environ, "TERM": "xterm-256color"},
        ) as proc:
            listener = asyncio.create_task(agent.run())
            try:
                return await proc.wait()
            finally:
                listener.cancel()
                with suppress(asyncio.CancelledError):
                    await listener
                if agent.failed:
                    print(
                        "Во время сеанса возникла ошибка передачи файлов или буфера обмена.",
                        file=sys.stderr,
                    )


if __name__ == "__main__":
    with suppress(KeyboardInterrupt, asyncio.CancelledError):
        sys.exit(asyncio.run(terminal()))

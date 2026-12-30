"""One private DJ2 repository. Only restored and byte-checked IDs enter retention.

The caller supplies a closed, private capture, never the running game directory.
The ledger orders snapshots independently of wall clock changes and identifies
a possible unverified snapshot left by a killed or partially successful backup.
"""

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

from omk.backups.backup_archive import SHA256, regular_file, validate_inventory
from omk.backups.backup_store import _json_read, _sync_directory
from omk.backups.offsite_process import bounded
from omk.backups.stopped_world_backup import inventory
from omk.shared.profiles import PROJECT_ROOT

BINARY = Path("/opt/omkalitycraft-owner/bin/restic-0.19.1")
PINS = PROJECT_ROOT / "deploy/offsite/offsite-tools.json"
HOST = "omk-dj2"
WORLD = "dj2-world"
GIB = 1024**3
OPTIONS = {"max_expanded_bytes": 16 * GIB, "path_policy": "linux-server"}
RETENTION = 13
CHECK_INTERVAL = 12
TAG = re.compile(r"omk-dj2-([a-f0-9]{64})-[a-f0-9]{32}")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _private(path):
    _require(
        path.is_dir() and path.resolve() == path, "Linked or missing DJ2 directory"
    )
    info = path.stat()
    _require(
        info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
        "Expected an owner-only DJ2 directory",
    )


def _permissions(folder):
    _private(folder)
    _private(folder / "repo")
    key = folder / "key"
    mode = key.lstat()
    _require(
        regular_file(key) in (64, 65)
        and mode.st_uid == os.geteuid()
        and mode.st_nlink == 1
        and stat.S_IMODE(mode.st_mode) == 0o600
        and re.fullmatch(rb"[a-f0-9]{64}\n?", key.read_bytes()),
        "Invalid private DJ2 repository password file",
    )
    pins = _json_read(PINS)
    (pin,) = (v for v in pins["artifacts"] if v["name"] == "restic")
    _require(
        pins["restic_version"] == "0.19.1"
        and BINARY.resolve() == BINARY
        and regular_file(BINARY) == pin["binary_bytes"]
        and not BINARY.stat().st_mode & 0o022,
        "Invalid pinned DJ2 binary",
    )
    with BINARY.open("rb") as stream:
        _require(
            hashlib.file_digest(stream, "sha256").hexdigest() == pin["binary_sha256"],
            "Unexpected restic digest",
        )


def _space(path, required):
    # The source capture has already been charged. Budget all-new blocks,
    # temporary metadata and an independent restore before touching retention.
    if shutil.disk_usage(path).free < 16 * GIB + 256 * 1024**2 + required:
        raise OSError("Insufficient space to preserve the DJ2 free-space reserve")


def _digest(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def _summary(raw):
    (summary,) = (
        msg
        for msg in map(json.loads, raw.splitlines())
        if msg["message_type"] == "summary"
    )
    return summary


@dataclass(frozen=True)
class _Repo:
    folder: Path
    lock: int

    def cli(self, *args, cwd=None):
        """Keep the advisory lock alive in the worker if the parent is killed."""
        return bounded(
            [
                str(BINARY),
                "--quiet",
                "--json",
                "--no-cache",
                "--repo",
                str(self.folder / "repo"),
                "--password-file",
                str(self.folder / "key"),
                *args,
            ],
            directory=cwd or self.folder,
            environment={
                "PATH": "/usr/bin:/bin",
                "HOME": str(self.folder),
                "TMPDIR": str(self.folder),
                "LANG": "C",
                "TZ": "UTC",
                "GOMAXPROCS": "1",
                "GOMEMLIMIT": "240MiB",
            },
            timeout=720,
            maximum=4 * 1024**2,
            inherited=(self.lock,),
        )

    def snapshots(self):
        rows = json.loads(self.cli("snapshots"))
        _require(isinstance(rows, list), "Unreadable DJ2 repository catalogue")
        result = {}
        for row in rows:
            sid = row["id"]
            (tag,) = row["tags"]
            _require(
                SHA256.fullmatch(sid)
                and sid not in result
                and row["hostname"] == HOST
                and TAG.fullmatch(tag)
                and len(row["paths"]) == 1
                and Path(row["paths"][0]).name == WORLD,
                "Unexpected snapshot in dedicated DJ2 repository",
            )
            result[sid] = tag
        return result

    def commit(self, state):
        """Atomically persist intent or proof before issuing any destructive command."""
        fd, name = tempfile.mkstemp(dir=self.folder, prefix=".ledger-")
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(json.dumps(state, sort_keys=True).encode())
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.folder / "ledger.json")
            _sync_directory(self.folder)
        finally:
            Path(name).unlink(missing_ok=True)

    def state(self):
        config = json.loads(self.cli("cat", "config"))
        rid = config["id"]
        _require(
            config["version"] == 2 and SHA256.fullmatch(rid), "Wrong repository type"
        )
        path = self.folder / "ledger.json"
        if not path.exists():
            _require(
                not path.is_symlink() and not self.snapshots(), "Unowned DJ2 snapshots"
            )
            self.commit(
                {
                    "repository": rid,
                    "sequence": 0,
                    "kept": [],
                    "retired": [],
                    "pending": None,
                    "needs_check": False,
                }
            )
        state = _json_read(path)
        sequence, kept, retired = state["sequence"], state["kept"], state["retired"]
        _require(
            state["repository"] == rid
            and type(state["needs_check"]) is bool
            and type(sequence) is int
            and sequence >= 0
            and isinstance(kept, list)
            and isinstance(retired, list)
            and len(kept) == min(sequence, RETENTION)
            and all(SHA256.fullmatch(sid) for sid in kept + retired)
            and len(set(kept + retired)) == len(kept) + len(retired)
            and (state["pending"] is None or TAG.fullmatch(state["pending"])),
            "DJ2 repository or retention ledger changed",
        )
        return state

    def reconcile(self, state):
        """Classify a partial result by its exact pre-recorded random tag."""
        found = self.snapshots()
        kept = set(state["kept"])
        unseen = found.keys() - kept - set(state["retired"])
        _require(
            kept <= found.keys()
            and len(unseen) <= 1
            and all(found[sid] == state["pending"] for sid in unseen),
            "Missing or unrecognized DJ2 snapshot, refusing rotation",
        )
        return sorted(found.keys() - kept)

    def verify(self, sid, expected, target):
        self.cli("restore", sid, "--target", str(target))
        _require(list(target.iterdir()) == [target / WORLD], "Unexpected restore root")
        files = inventory(target / WORLD, world_name=WORLD, **OPTIONS)
        _require(_digest(files) == expected, "DJ2 restore differs from captured files")
        return sum(v["bytes"] for v in files.values())

    def check(self):
        result = _summary(self.cli("check", "--read-data"))
        _require(result["num_errors"] == 0, "Restic full data check failed")

    def confirm(self, state, sid):
        # A failed periodic read must leave the preceding retention set intact.
        # The next scheduled capture repeats that check before advancing.
        sequence = state["sequence"] + 1
        due = sequence == 1 or sequence % CHECK_INTERVAL == 0
        if due:
            self.check()
        kept = [*state["kept"], sid]
        state.update(
            sequence=sequence,
            kept=kept[-RETENTION:],
            retired=state["retired"] + kept[:-RETENTION],
            pending=None,
            needs_check=due and sequence > RETENTION,
        )
        self.commit(state)

    def rotate(self, state):
        if state["retired"]:
            self.cli("forget", *state["retired"])
        _require(
            set(self.snapshots()) == set(state["kept"]), "Unexpected retention result"
        )
        if state["needs_check"]:
            size = sum(
                regular_file(p)
                for p in (self.folder / "repo").rglob("*")
                if not p.is_dir()
            )
            _space(self.folder, size)
            self.cli("prune", "--max-unused", "0")
            self.check()
            state["needs_check"] = False
            self.commit(state)


@contextlib.contextmanager
def _locked(folder: Path) -> Generator[_Repo]:
    if os.name != "posix":
        raise RuntimeError("The DJ2 publisher needs a POSIX host")
    import fcntl  # noqa: PLC0415

    _permissions(folder)
    fd = os.open(folder / "lock", os.O_NOFOLLOW | os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+b"):
        # A mirror reader holds a shared lock only while opening an object.
        # Wait for admission, never retry backup, save or retention operations.
        for attempt in range(21):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == 20:
                    raise
                time.sleep(0.2)
        repo = _Repo(folder, fd)
        if any((folder / "repo" / "locks").iterdir()):
            repo.cli("unlock")  # Stale restic locks only, never --remove-all.
        yield repo


def initialize(folder: Path) -> dict:
    """Bind the owner ledger to an existing, empty v2 repo or check its identity."""
    with _locked(folder) as repo:
        state = repo.state()
        repo.reconcile(state)
        return state


def _mirror(folder, kept):
    from omk.backups.dj2_mirror import publish_generation  # noqa: PLC0415

    try:
        publish_generation(folder, tuple(kept))
    except OSError, ValueError, RuntimeError, KeyError:
        return False
    return True


def publish(folder: Path, source: Path, files: dict) -> dict:
    """Verify one stable DJ2 capture and retain the last 13 verified snapshots."""
    validate_inventory(files, **OPTIONS)
    _private(source)
    _require(
        list(source.iterdir()) == [source / WORLD]
        and not (source / WORLD).is_symlink()
        and WORLD + "/level.dat" in files
        and all(k.startswith(WORLD + "/") for k in files),
        "Expected a staged DJ2 capture",
    )
    size = sum(v["bytes"] for v in files.values())
    digest = _digest(files)
    with _locked(folder) as repo:
        _space(folder, 2 * size + len(files) * 4096)
        state = repo.state()
        # No later rotation or mirror publication can skip a failed post-prune check.
        if state["needs_check"]:
            repo.check()
            state["needs_check"] = False
        tag = f"omk-dj2-{digest}-{secrets.token_hex(16)}"
        state.update(retired=repo.reconcile(state), pending=tag)
        repo.commit(state)
        summary = _summary(
            repo.cli(
                "backup", "--force", "--host", HOST, "--tag", tag, WORLD, cwd=source
            )
        )
        sid = summary["snapshot_id"]
        _require(
            SHA256.fullmatch(sid)
            and summary["total_files_processed"] == len(files)
            and summary["total_bytes_processed"] == size
            and repo.snapshots().get(sid) == tag,
            "Incomplete DJ2 snapshot",
        )
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            repo.verify(sid, digest, Path(temp))
        repo.confirm(state, sid)
        repo.rotate(state)
        ready = _mirror(folder, state["kept"])
        return {
            "id": sid,
            "bytes": size,
            "count": len(state["kept"]),
            "mirror_ready": ready,
        }


def restore(folder: Path, snapshot_id: str, destination: Path) -> dict:
    """Restore a confirmed full ID under a fresh private destination, without cutover."""
    _require(SHA256.fullmatch(snapshot_id), "Expected a full DJ2 snapshot ID")
    _private(destination.parent)
    _require(
        not destination.exists() and not destination.is_symlink(),
        "Restore target exists",
    )
    with _locked(folder) as repo:
        state = repo.state()
        _require(snapshot_id in state["kept"], "Snapshot not in DJ2 ledger")
        tag = repo.snapshots()[snapshot_id]
        _space(destination.parent, OPTIONS["max_expanded_bytes"])
        with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
            pending = Path(temp) / "restored"
            pending.mkdir(mode=0o700)
            size = repo.verify(snapshot_id, tag.split("-")[2], pending)
            _require(
                not destination.exists() and not destination.is_symlink(),
                "Restore target exists",
            )
            pending.rename(destination)
            _sync_directory(destination.parent)
        return {"id": snapshot_id, "bytes": size, "count": len(state["kept"])}

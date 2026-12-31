"""One private repository per game profile. Only restored and byte-checked IDs enter retention.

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
MAX_RETENTION = 673
CHECK_INTERVAL = 12
WORLDS = {"dj2": WORLD, "cte2": "world", "horizon": "world", "pumpkin": "world"}
TAG = re.compile(r"omk-(?:dj2|cte2|horizon|pumpkin)-([a-f0-9]{64})-[a-f0-9]{32}")


def _world(profile):
    _require(profile in WORLDS, "Unknown backup profile")
    return WORLDS[profile]


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _valid_roots(paths, profile):
    names = sorted(path.name for path in paths)
    return len({path.parent for path in paths}) == 1 and (
        names == [_world(profile)]
        or (profile == "pumpkin" and names == ["plugins", "world"])
    )


def _utilities(root, profile):
    # Only a staged or restored Pumpkin tree may contain a second root.
    paths = list(root.iterdir())
    _require(
        _valid_roots(paths, profile)
        and all(not p.is_symlink() and p.is_dir() for p in paths),
        "Expected a staged world for this profile",
    )
    if len(paths) == 1:
        return {}
    folder = root / "plugins"
    for child in ("data", "omkality-utilities"):
        _require(list(folder.iterdir()) == [folder / child], "Unexpected plugin tree")
        folder /= child
        _require(not folder.is_symlink() and folder.is_dir(), "Linked plugin data")
    files = {}
    for path in folder.iterdir():
        _require(path.name in {"homes.json", "claims.json"}, "Unexpected plugin file")
        size = regular_file(path)
        _require(size <= 16 * 1024**2, "Pumpkin utilities file too large")
        with path.open("rb") as stream:
            files[path.relative_to(root).as_posix()] = {
                "bytes": size,
                "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
            }
    _require(files, "Empty plugin tree")
    return files


def _private(path):
    _require(
        path.is_dir() and path.resolve() == path, "Linked or missing DJ2 directory"
    )
    info = path.stat()
    _require(
        info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
        "Expected an owner-only DJ2 directory",
    )


def _configured_keep(folder: Path) -> tuple[int, bool]:
    path = folder / "retention.json"
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return RETENTION, False
    _require(
        regular_file(path) <= 512
        and mode.st_uid == os.geteuid()
        and mode.st_nlink == 1
        and stat.S_IMODE(mode.st_mode) == 0o600,
        "Expected an owner-only DJ2 retention policy",
    )

    def unique(pairs):
        data = dict(pairs)
        _require(len(data) == len(pairs), "Duplicate DJ2 retention key")
        return data

    data = json.loads(path.read_bytes(), object_pairs_hook=unique)
    _require(
        isinstance(data, dict)
        and set(data) in ({"schema", "keep"}, {"schema", "keep", "adaptive"})
        and data.get("adaptive", True) is True
        and type(data["schema"]) is int
        and data["schema"] == 1
        and type(data["keep"]) is int
        and RETENTION <= data["keep"] <= MAX_RETENTION,
        "Invalid DJ2 retention policy",
    )
    return data["keep"], data.get("adaptive", False)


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


def _repo_bytes(folder):
    return sum(
        regular_file(path) for path in (folder / "repo").rglob("*") if not path.is_dir()
    )


def _capacity(folder, size):
    # The current capture still occupies disk. Add back only Restic itself
    # to avoid feedback as it grows. Leave space for a second repo on prune.
    used = _repo_bytes(folder)
    free = shutil.disk_usage(folder).free
    headroom = max(40 * GIB, 18 * GIB + 3 * size)
    budget = min(16 * GIB, max(0, free + used - headroom) // 2)
    return {"repository_bytes": used, "budget_bytes": budget, "free_bytes": free}


def _window(count, ceiling, capacity):
    # A snapshot's logical bytes are not its unique contribution. Shed at
    # most 1/8 of prior history (rounded up), then remeasure after prune.
    if capacity is None or count <= RETENTION:
        return ceiling
    used, budget = capacity["repository_bytes"], capacity["budget_bytes"]
    if used <= budget:
        return ceiling
    target = count * 9 * budget // (10 * used)
    batch = (count - 1 + 7) // 8
    return min(ceiling, max(RETENTION, count - batch, target))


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
    profile: str

    def valid_tag(self, tag):
        return TAG.fullmatch(tag) and tag.startswith(f"omk-{self.profile}-")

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
                and row["hostname"] == f"omk-{self.profile}"
                and self.valid_tag(tag)
                and _valid_roots([Path(p) for p in row["paths"]], self.profile),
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
                    "profile": self.profile,
                    "sequence": 0,
                    "keep": RETENTION,
                    "adaptive": False,
                    "evicted": 0,
                    "kept": [],
                    "retired": [],
                    "pending": None,
                    "needs_check": False,
                }
            )
        state = _json_read(path)
        sequence, kept, retired = state["sequence"], state["kept"], state["retired"]
        # Legacy ledgers have already discarded sequence - RETENTION verified
        # points. Raising the target cannot make those missing IDs reappear.
        if "keep" not in state and "evicted" not in state and type(sequence) is int:
            state.update(keep=RETENTION, evicted=max(0, sequence - RETENTION))
        state.setdefault("adaptive", False)
        _require(
            state["repository"] == rid
            and state.get("profile", "dj2") == self.profile
            and type(state["adaptive"]) is bool
            and type(state["needs_check"]) is bool
            and type(sequence) is int
            and sequence >= 0
            and isinstance(kept, list)
            and isinstance(retired, list)
            and type(state.get("keep")) is int
            and RETENTION <= state["keep"] <= MAX_RETENTION
            and type(state.get("evicted")) is int
            and 0 <= state["evicted"] <= max(0, sequence - RETENTION)
            and min(sequence, RETENTION)
            <= len(kept)
            == sequence - state["evicted"]
            <= state["keep"]
            and all(SHA256.fullmatch(sid) for sid in kept + retired)
            and len(set(kept + retired)) == len(kept) + len(retired)
            and (state["pending"] is None or self.valid_tag(state["pending"])),
            "DJ2 repository or retention ledger changed",
        )
        return state

    def extend(self, state):
        # A lost setting or deployment of an older config cannot truncate history.
        # Restore consults only the stored ledger, not the current write policy.
        keep, adaptive = _configured_keep(self.folder)
        if keep > state["keep"] or (adaptive and not state["adaptive"]):
            state["keep"] = max(keep, state["keep"])
            state["adaptive"] |= adaptive
            self.commit(state)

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
        world = _world(self.profile)
        utilities = _utilities(target, self.profile)
        files = inventory(target / world, world_name=world, **OPTIONS)
        if utilities:
            files.update(utilities)
            validate_inventory(files, **OPTIONS)
        _require(_digest(files) == expected, "DJ2 restore differs from captured files")
        return sum(v["bytes"] for v in files.values())

    def check(self):
        result = _summary(self.cli("check", "--read-data"))
        _require(result["num_errors"] == 0, "Restic full data check failed")

    def confirm(self, state, sid, size):
        sequence = state["sequence"] + 1
        kept = [*state["kept"], sid]
        capacity = _capacity(self.folder, size) if state["adaptive"] else None
        limit = _window(len(kept), state["keep"], capacity)
        removed = kept[:-limit]
        evicted = state["evicted"] + len(removed)
        # When already at the protected minimum, batch garbage collection
        # on the regular cadence instead of repacking all shared data twice an hour.
        pressure = bool(removed) and limit < state["keep"] and len(kept) > RETENTION + 1
        due = sequence == 1 or sequence % CHECK_INTERVAL == 0 or pressure
        prune = (due and evicted > 0) or state["needs_check"]
        if due:
            self.check()
        if removed or prune:
            # Do not surrender any confirmed ID in the hope of freeing
            # enough space for prune. Even forget alone frees almost nothing.
            _space(self.folder, _repo_bytes(self.folder))
        state.update(
            sequence=sequence,
            evicted=evicted,
            kept=kept[-limit:],
            retired=state["retired"] + removed,
            pending=None,
            needs_check=prune,
        )
        self.commit(state)

    def rotate(self, state):
        if state["retired"]:
            self.cli("forget", *state["retired"])
        _require(
            set(self.snapshots()) == set(state["kept"]), "Unexpected retention result"
        )
        if state["needs_check"]:
            _space(self.folder, _repo_bytes(self.folder))
            self.cli("prune", "--max-unused", "0")
            self.check()
            state["needs_check"] = False
            self.commit(state)


@contextlib.contextmanager
def _locked(folder: Path, profile="dj2") -> Generator[_Repo]:
    if os.name != "posix":
        raise RuntimeError("The DJ2 publisher needs a POSIX host")
    import fcntl  # noqa: PLC0415

    _world(profile)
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
        repo = _Repo(folder, fd, profile)
        if any((folder / "repo" / "locks").iterdir()):
            repo.cli("unlock")  # Stale restic locks only, never --remove-all.
        yield repo


def initialize(folder: Path, *, profile="dj2") -> dict:
    """Check repository ownership and persist any increase in retention."""
    with _locked(folder, profile) as repo:
        state = repo.state()
        repo.reconcile(state)
        repo.extend(state)
        return state


def confirm_initial_limit(folder: Path, *, previous: int, requested: int) -> None:
    """Explicitly correct a new repository's ceiling before it exceeds the protected floor.

    This operation never forgets a snapshot or runs maintenance. Ordinary writes
    cannot reduce the pinned maximum by editing or removing the policy file.
    """
    with _locked(folder) as repo:
        state = repo.state()
        _require(
            type(previous) is int
            and type(requested) is int
            and RETENTION <= requested < previous == state["keep"]
            and _configured_keep(folder) == (requested, state["adaptive"])
            and state["sequence"] <= RETENTION
            and not state["evicted"]
            and not state["retired"]
            and state["pending"] is None
            and not state["needs_check"]
            and not repo.reconcile(state),
            "Cannot change the initial DJ2 retention ceiling",
        )
        state["keep"] = requested
        repo.commit(state)


def _mirror(folder, kept):
    from omk.backups.dj2_mirror import publish_generation  # noqa: PLC0415

    try:
        publish_generation(folder, tuple(kept))
    except OSError, ValueError, RuntimeError, KeyError:
        return False
    return True


def publish(folder: Path, source: Path, files: dict, *, profile="dj2") -> dict:
    """Verify a profile capture and rotate only above the confirmed retention limit."""
    world = _world(profile)
    validate_inventory(files, **OPTIONS)
    _private(source)
    utilities = _utilities(source, profile)
    _require(
        world + "/level.dat" in files
        and {k: v for k, v in files.items() if not k.startswith(world + "/")}
        == utilities,
        "Unexpected files in staged world",
    )
    sources = (world, "plugins") if utilities else (world,)
    size = sum(v["bytes"] for v in files.values())
    digest = _digest(files)
    with _locked(folder, profile) as repo:
        _space(folder, 2 * size + len(files) * 4096)
        state = repo.state()
        repo.extend(state)
        # No later rotation or mirror publication can skip a failed post-prune check.
        if state["adaptive"]:
            # Allow for restore()'s full 16 GiB admission above the base
            # reserve, in addition to this backup and its verification.
            _space(folder, OPTIONS["max_expanded_bytes"] + 2 * size + len(files) * 4096)
        if state["needs_check"]:
            repo.check()
            # Preserve the cleanup obligation until a later verified
            # publication completes BOTH prune and the post-prune check.
        tag = f"omk-{profile}-{digest}-{secrets.token_hex(16)}"
        state.update(retired=repo.reconcile(state), pending=tag)
        repo.commit(state)
        summary = _summary(
            repo.cli(
                "backup",
                "--force",
                "--host",
                f"omk-{profile}",
                "--tag",
                tag,
                *sources,
                cwd=source,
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
        repo.confirm(state, sid, size)
        repo.rotate(state)
        ready = _mirror(folder, state["kept"])
        return {
            "id": sid,
            "bytes": size,
            "count": len(state["kept"]),
            "mirror_ready": ready,
            "keep": state["keep"],
            "capacity": _capacity(folder, size) if state["adaptive"] else None,
        }


def restore(
    folder: Path, snapshot_id: str, destination: Path, *, profile="dj2"
) -> dict:
    """Restore a confirmed full ID under a fresh private destination, without cutover."""
    _require(SHA256.fullmatch(snapshot_id), "Expected a full DJ2 snapshot ID")
    _private(destination.parent)
    _require(
        not destination.exists() and not destination.is_symlink(),
        "Restore target exists",
    )
    with _locked(folder, profile) as repo:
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

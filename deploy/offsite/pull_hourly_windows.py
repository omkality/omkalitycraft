"""Download verified ZIP archives and encrypted Restic objects over restricted SSH."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

SNAPSHOT = re.compile(r"snapshot-[a-f0-9]{32}")
SHA256 = re.compile(r"[a-f0-9]{64}")
RETENTION = 6
LEGACY_EXTRAS = ("cte2", "horizon")
EXTRA_PROFILES = (*LEGACY_EXTRAS, "pumpkin")
LEGACY_PROFILES = b"OmkalityCraft Windows receiver v1: dj2 cte2 horizon\n"
ALL_PROFILES = b"OmkalityCraft Windows receiver v2: dj2 cte2 horizon pumpkin\n"


def _remote(args, request, *, output=subprocess.PIPE, timeout=20):
    profile = getattr(args, "profile", "dj2")
    if profile != "dj2":
        if profile not in EXTRA_PROFILES:
            raise ValueError("Invalid backup profile")
        request = f"profile {profile} {request}"
    result = subprocess.run(
        [
            str(args.ssh),
            "-F",
            str(args.ssh_config),
            "-T",
            "omk-hourly-backup",
            request,
        ],
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.DEVNULL,
        # The scheduled pythonw process has no console for ssh to inherit.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=timeout,
        check=True,
    )
    return result.stdout


def _metadata(value):
    if (
        set(value) != {"snapshot", "time", "sequence", "bytes", "sha256"}
        or not SNAPSHOT.fullmatch(value["snapshot"])
        or not SHA256.fullmatch(value["sha256"])
        or type(value["bytes"]) is not int
        or not 0 < value["bytes"] <= 17 * 1024**3
        or type(value["sequence"]) is not int
        or value["sequence"] < 1
        or datetime.fromisoformat(value["time"]).tzinfo is None
    ):
        raise ValueError("Invalid backup metadata")
    return value


def _not_link(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError("Linked backup path")


def _stored(folder):
    _not_link(folder)
    manifest = folder / "backup.json"
    archive = folder / "archive.zip"
    _not_link(manifest)
    _not_link(archive)
    if {path.name for path in folder.iterdir()} != {"backup.json", "archive.zip"}:
        raise ValueError("Unexpected files in the backup folder")
    if not manifest.is_file() or manifest.stat().st_size > 4096:
        raise ValueError("Missing backup metadata")
    row = _metadata(json.loads(manifest.read_text(encoding="utf-8")))
    if row["snapshot"] != folder.name or archive.stat().st_size != row["bytes"]:
        raise ValueError("Backup metadata and files differ")
    return row


def _verify(archive, row):
    if archive.stat().st_size != row["bytes"]:
        raise ValueError("World archive size mismatch")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
            raise ValueError("World archive SHA-256 mismatch")


def _fetch(args, row):
    folder = args.destination / row["snapshot"]
    suffix = row["snapshot"] + " " + row["sha256"]
    try:
        if folder.exists() or folder.is_symlink():
            if _stored(folder) != row:
                raise ValueError("Local copy differs from the source")
            _verify(folder / "archive.zip", row)
        else:
            _remote(args, "copying " + suffix)
            staging = args.destination / ("." + row["snapshot"] + ".incoming")
            _not_link(staging)
            staging.mkdir(exist_ok=True)
            archive = staging / "archive.zip"
            marker = staging / "backup.json"
            _not_link(archive)
            _not_link(marker)
            with archive.open("wb") as stream:
                # Stop a suspended connection via both the SSH config and timeout.
                _remote(args, "get " + row["snapshot"], output=stream, timeout=3600)
                stream.flush()
                os.fsync(stream.fileno())
            _verify(archive, row)
            marker.write_text(json.dumps(row), encoding="utf-8")
            staging.rename(folder)
        return suffix
    except OSError, ValueError, subprocess.SubprocessError:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            _remote(args, "failed " + suffix)
        raise


def _prune(destination):
    folders = []
    for path in destination.iterdir():
        if SNAPSHOT.fullmatch(path.name):
            try:
                folders.append((_stored(path)["sequence"], path))
            except OSError, ValueError, KeyError, TypeError:
                continue
    for _, path in sorted(folders)[:-RETENTION]:
        (path / "archive.zip").unlink()
        (path / "backup.json").unlink()
        path.rmdir()


def sync(args, previous, *, waiting=False):
    """Pull missing verified generations, then retire only this job's old pairs."""
    raw = _remote(args, "list")
    remote = json.loads(raw) if len(raw) <= 8192 else None
    if not isinstance(remote, list) or len(remote) > RETENTION:
        raise ValueError("Invalid backup listing")
    profile = getattr(args, "profile", "dj2")
    rows = sorted(map(_metadata, remote), key=lambda row: row["sequence"])
    for path in (args.destination, *args.destination.parents):
        _not_link(path)
    if not args.destination.anchor or not Path(args.destination.anchor).is_dir():
        if rows:
            row = rows[-1]
            _remote(args, "failed " + row["snapshot"] + " " + row["sha256"])
        raise OSError("Backup drive is unavailable")
    args.destination.mkdir(parents=True, exist_ok=True)
    if not remote and profile in EXTRA_PROFILES:
        if (
            waiting
            and profile == "pumpkin"
            and not previous
            and not any(SNAPSHOT.fullmatch(p.name) for p in args.destination.iterdir())
        ):
            return []
        raise ValueError("No verified ZIP is available")
    acked = set(previous)
    for row in rows:
        snapshot = row["snapshot"]
        if snapshot in acked:
            try:
                if _stored(args.destination / snapshot) == row:
                    continue
            except OSError, ValueError, KeyError, TypeError:
                pass
        suffix = _fetch(args, row)
        _remote(args, "complete " + suffix)
        acked.add(snapshot)
    _prune(args.destination)
    return [row["snapshot"] for row in rows if row["snapshot"] in acked]


# This script is copied to Windows as a standalone file. No Restic password or
# Python packages from the owner backend are installed on the receiving computer.
MEMBER = re.compile(
    r"(?:keys|index|snapshots)/[0-9a-f]{64}|data/([0-9a-f]{2})/\1[0-9a-f]{62}"
)
LIMIT = 8 * 1024**2
FAILURES = (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def _head(args):
    raw = _remote(args, "restic-head")
    if getattr(args, "profile", "dj2") == "pumpkin" and raw == b"pending\n":
        return None
    generation = raw.decode("ascii").removesuffix("\n")
    if not SHA256.fullmatch(generation):
        raise ValueError("Invalid Restic generation")
    return generation


def _member(name, row):
    if name != "config" and not MEMBER.fullmatch(name):
        raise ValueError("Invalid Restic object name")
    if (
        not isinstance(row, dict)
        or set(row) != {"bytes", "sha256"}
        or type(row["bytes"]) is not int
        or not 0 < row["bytes"] <= 1024**3
        or not SHA256.fullmatch(row["sha256"])
        or (name != "config" and name.split("/")[-1] != row["sha256"])
    ):
        raise ValueError("Invalid Restic object metadata")


def _manifest(raw, generation):
    if len(raw) > LIMIT or hashlib.sha256(raw).hexdigest() != generation:
        raise ValueError("Invalid Restic generation digest")
    data = json.loads(raw)
    if (
        not isinstance(data, dict)
        or set(data) != {"files", "snapshot", "schema"}
        or data["schema"] != 1
    ):
        raise ValueError("Unknown Restic mirror schema")
    files = data["files"]
    if not isinstance(files, dict) or not 0 < len(files) <= 16_384:
        raise ValueError("Invalid Restic object count")
    for name, row in files.items():
        _member(name, row)
    if (
        not SHA256.fullmatch(data["snapshot"])
        or "snapshots/" + data["snapshot"] not in files
        or {name.split("/")[0] for name in files}
        != {"config", "keys", "data", "index", "snapshots"}
        or sum(r["bytes"] for r in files.values()) > 128 * 1024**3
    ):
        raise ValueError("Invalid Restic inventory")
    return files


def _atomic(path, raw):
    _not_link(path)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _object(folder, name):
    path = folder / "repo" / name
    for part in (path, *path.parents):
        _not_link(part)
    return path


def _matches(path, row):
    if not path.is_file() or path.stat().st_size != row["bytes"]:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == row["sha256"]


def _receive(args, folder, name, row, sources):
    path = _object(folder, name)
    if _matches(path, row):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # A killed SSH process must not leave a partial pack inside the repo.
    tmp = folder / "transfer.incoming"
    _not_link(tmp)
    tmp.unlink(missing_ok=True)
    try:
        with tmp.open("xb") as stream:
            for previous, files in sources:
                if files.get(name) != row:
                    continue
                old = _object(previous, name)
                if _matches(old, row):
                    try:
                        os.link(old, path)
                    except OSError:
                        with old.open("rb") as source:
                            shutil.copyfileobj(source, stream, length=1024**2)
                        break
                    else:
                        return
            else:
                request = f"restic-get {folder.name} {row['sha256']}"
                _remote(args, request, output=stream, timeout=600)
            stream.flush()
            os.fsync(stream.fileno())
        if not _matches(tmp, row):
            raise ValueError("Restic object digest mismatch")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _previous(root, generation):
    sources = []
    for path in root.iterdir():
        if not SHA256.fullmatch(path.name) or path.name == generation:
            continue
        _not_link(path)
        marker = path / "mirror.json"
        _not_link(marker)
        if marker.is_file() and marker.stat().st_size <= LIMIT:
            sources.append((path, _manifest(marker.read_bytes(), path.name)))
    return sources


def _retire(folder, files):
    # Only retire objects listed by a recognized, digest-bound manifest. Never
    # walk into arbitrary folders or delete unrecognized files on a backup drive.
    locks = _object(folder, "locks")
    if locks.is_dir() and any(locks.iterdir()):
        return
    directories = {locks}
    for name in files:
        p = _object(folder, name)
        p.unlink(missing_ok=True)
        directories.update(p.parents[: len(name.split("/"))])
    for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        _not_link(path)
        if path.is_dir():
            path.rmdir()
    for item in (folder / "verified", folder / "transfer.incoming"):
        _not_link(item)
        item.unlink(missing_ok=True)
    (folder / "mirror.json").unlink()
    folder.rmdir()


def _fingerprint(folder, files):
    # Skip a second full-disk pass only for an acknowledged generation with
    # identical object sizes, file identities and modification times.
    root = _object(folder, "locks").parent
    if not root.is_dir():
        return None
    expected = {"locks"}
    for name in files:
        expected.add(name)
        expected.update(
            parent.as_posix() for parent in Path(name).parents if str(parent) != "."
        )
    for name in ("", *sorted(expected - set(files))):
        directory = _object(folder, name)
        if not directory.is_dir():
            return None
        for path in directory.iterdir():
            if path.relative_to(root).as_posix() not in expected:
                raise ValueError("Unexpected local Restic object")
    h = hashlib.sha256()
    for name in files:
        p = _object(folder, name)
        if not p.is_file():
            return None
        info = p.stat()
        if info.st_size != files[name]["bytes"]:
            return None
        h.update(f"{name} {info.st_ino} {info.st_size} {info.st_mtime_ns}\n".encode())
    return h.hexdigest()


def _mirror(args, root, generation):
    folder = root / generation
    _not_link(folder)
    folder.mkdir(exist_ok=True)
    marker = folder / "mirror.json"
    _not_link(marker)
    if marker.is_file() and marker.stat().st_size <= LIMIT:
        files = _manifest(marker.read_bytes(), generation)
    else:
        raw = _remote(args, "restic-list " + generation)
        files = _manifest(raw, generation)
        _atomic(marker, raw)
    sources = _previous(root, generation)
    current = root / "CURRENT"
    verified = folder / "verified"
    _not_link(current)
    _not_link(verified)
    if (
        not sources
        and current.is_file()
        and current.stat().st_size == 65
        and current.read_bytes() == (generation + "\n").encode()
        and verified.is_file()
        and verified.stat().st_size == 64
        and verified.read_text("ascii") == _fingerprint(folder, files)
    ):
        return
    deadline = time.monotonic() + 20 * 60
    for name, row in files.items():
        if time.monotonic() >= deadline:
            raise TimeoutError("Restic transfer will resume next scheduled run")
        _receive(args, folder, name, row, sources)
    _object(folder, "locks").mkdir(exist_ok=True)
    stamp = _fingerprint(folder, files)
    if not stamp or _head(args) != generation:
        raise ValueError("Restic generation rotated during transfer")
    _atomic(current, (generation + "\n").encode())
    _remote(args, "restic-complete " + generation)
    _atomic(verified, stamp.encode())
    for previous, inventory in sources:
        _retire(previous, inventory)


def sync_restic(args):
    """Verify the mirror, or return None for Pumpkin awaiting its first snapshot."""
    generation = _head(args)
    root = args.destination / "restic"
    for path in (root, *root.parents):
        _not_link(path)
    if not root.anchor or not Path(root.anchor).is_dir():
        raise OSError("Backup drive is unavailable")
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "lock"
    _not_link(lock)
    with lock.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415

            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # noqa: PLC0415

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        if generation is None:
            if any(path != lock for path in root.iterdir()):
                raise ValueError("Restic generation missing after an earlier transfer")
            return None
        _mirror(args, root, generation)
    return generation


def _pull(args, previous, *, last_generation=None):
    row = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "received": previous,
    }
    try:
        generation = sync_restic(args)
        if generation is None:
            if last_generation is not None:
                raise ValueError("Previously confirmed Restic generation missing")
            row["restic"] = {"ok": False, "pending": True}
        else:
            row["restic"] = {"ok": True, "generation": generation}
    except FAILURES as error:
        row["restic"] = {"ok": False, "error": type(error).__name__}
        if last_generation is not None:
            row["restic"]["last_generation"] = last_generation
    try:
        waiting = row["restic"].get("pending", False)
        received = sync(args, previous, waiting=waiting)
        row.update(received=received, zip_ok=bool(received) or not waiting)
        if waiting:
            # A normal initial wait can finish the job without a backup receipt.
            row["pending"] = True
    except FAILURES as error:
        row.update(zip_ok=False, error=type(error).__name__)
    row["ok"] = row["zip_ok"] and row["restic"]["ok"]
    return row


def _marker(path, *expected):
    _not_link(path)
    if not path.exists():
        return None
    if (
        not path.is_file()
        or path.stat().st_size not in {len(entry) for entry in expected}
        or (value := path.read_bytes()) not in expected
    ):
        raise ValueError("Unexpected receiver marker")
    return value


def _profile_args(args, profile):
    if profile == "dj2":
        return args
    if profile not in EXTRA_PROFILES:
        raise ValueError("Invalid backup profile")
    folder = args.destination / profile
    for path in (folder, *folder.parents):
        _not_link(path)
    if not folder.anchor or not Path(folder.anchor).is_dir():
        raise OSError("Backup drive is unavailable")
    marker = folder / ".omk-receiver"
    expected = f"OmkalityCraft Windows receiver v1: {profile}\n".encode()
    # Never adopt an existing directory: retention and repair must touch
    # only a profile directory explicitly created for this receiver.
    if not folder.exists():
        folder.mkdir(parents=True)
        with marker.open("xb") as stream:
            stream.write(expected)
            stream.flush()
            os.fsync(stream.fileno())
    if not _marker(marker, expected):
        raise ValueError("Unmanaged backup directory")
    return argparse.Namespace(
        ssh=args.ssh,
        ssh_config=args.ssh_config,
        destination=folder,
        state=folder / "state.json",
        profile=profile,
    )


def _run_profile(args, profile):
    try:
        local = _profile_args(args, profile)
        for path in (local.state, *local.state.parents):
            _not_link(path)
        previous = []
        last_generation = None
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            state = json.loads(local.state.read_bytes())
            last = state.get("restic") if isinstance(state, dict) else None
            if profile == "pumpkin" and isinstance(last, dict):
                value = last.get("generation", last.get("last_generation"))
                if isinstance(value, str) and SHA256.fullmatch(value):
                    last_generation = value
            saved = state["received"]
            if isinstance(saved, list) and all(SNAPSHOT.fullmatch(s) for s in saved):
                previous = saved
        row = _pull(local, previous, last_generation=last_generation)
        _atomic(local.state, json.dumps(row).encode())
        return row["ok"] or row.get("pending", False)
    except FAILURES:
        # A missing drive, an occupied folder or a failed state write must
        # never cancel the other profiles or cause a write outside their roots.
        return False


def _run(args):
    marker = Path(__file__ + ".all-profiles")
    selected = (
        ALL_PROFILES
        if args.all_profiles
        else _marker(marker, LEGACY_PROFILES, ALL_PROFILES)
    )
    if selected is None:
        return _run_profile(args, "dj2")
    extras = LEGACY_EXTRAS if selected == LEGACY_PROFILES else EXTRA_PROFILES
    profiles = ("dj2", *extras)
    state = Path(os.path.abspath(args.state))
    if any(
        state.is_relative_to(Path(os.path.abspath(args.destination / p)))
        for p in extras
    ):
        raise ValueError("Existing DJ2 state overlaps another profile")
    # A slow first mirror must not keep other servers offline for an entire
    # scheduled interval. Each worker owns a separate root and receipt file.
    with ThreadPoolExecutor(max_workers=len(profiles)) as pool:
        pending = [pool.submit(_run_profile, args, p) for p in profiles]
        return all(job.result() for job in pending)


def main():
    """Run one scheduled synchronization, optionally covering all four worlds."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--ssh", type=Path, required=True)
    parser.add_argument("--ssh-config", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--all-profiles", action="store_true")
    args = parser.parse_args()
    return int(not _run(args))


if __name__ == "__main__":
    raise SystemExit(main())

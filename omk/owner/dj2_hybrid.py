"""Fence a scheduled save and confirm the configured backup histories."""

import hashlib
import re
import sys
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from omk.backups.backup_store import _sync_directory, read_snapshot_manifest
from omk.owner.admin import AdminError, OperatorConfig, _read_json, _write_private
from omk.owner.hourly_backup_schedule import MOSCOW, hybrid_boundaries
from omk.shared.fs import regular

HYBRID_MINUTES = {"dj2": 0, "cte2": 10, "horizon": 20, "pumpkin": 25}


def _initial_zip(config: OperatorConfig, folder: Path, cutoff: datetime) -> bool:
    # On switchover, credit an existing verified ZIP from this daily window.
    # Later manual archives never move the scheduled daily boundary.
    path = folder / "latest.json"
    if not path.exists():
        return False
    try:
        latest = _read_json(path, config.private)
        snapshot = latest.get("snapshot", "")
        if (
            latest.get("stage") != "complete"
            or not re.fullmatch("snapshot-[a-f0-9]{32}", snapshot)
            or datetime.fromisoformat(latest["time"]) < cutoff
        ):
            return False
        root = folder / "store" / snapshot
        archive, metadata = root / "archive.zip", root / "manifest.json"
        if not all(regular(p, config.private) for p in (archive, metadata)):
            return False
        manifest = read_snapshot_manifest(archive, metadata)
        with archive.open("rb") as stream:
            return (
                hashlib.file_digest(stream, "sha256").hexdigest() == manifest["sha256"]
            )
    except OSError, RuntimeError, KeyError, TypeError, ValueError:
        # A broken ZIP store must not prevent the independent Restic attempt.
        return False


def publish_restic(folder: Path, source: Path, files: dict) -> dict:
    """Load the Linux writer only for an explicitly selected DJ2 hybrid job."""
    from omk.backups.dj2_restic import publish  # noqa: PLC0415

    return publish(folder / "restic", source, files)


class HybridSlot:
    """Track a single scheduled attempt under the existing owner lock."""

    def __init__(
        self, config: OperatorConfig, folder: Path, now: datetime, *, profile="dj2"
    ):
        if profile not in HYBRID_MINUTES:
            raise AdminError("Unsupported backup profile")
        self.profile = profile
        self.config = config
        self.folder = folder
        offset = timedelta(minutes=HYBRID_MINUTES[profile])
        slot, cutoff = hybrid_boundaries(now - offset)
        self.slot, self.cutoff = slot + offset, cutoff + offset
        self.daily: datetime | None = None

    def _record(self, filename: str, stage: str, **fields) -> None:
        _write_private(
            self.folder / filename,
            self.config.private,
            {
                "stage": stage,
                "time": datetime.now(UTC).isoformat(timespec="seconds"),
                "slot": self.slot.isoformat(),
                **fields,
            },
        )
        _sync_directory(self.folder)

    def _checkpoint(self, stage: str) -> None:
        self._record(
            "hybrid.json", stage, daily=self.daily.isoformat() if self.daily else None
        )

    def reserve(self) -> bool:
        """Fence this slot before sending save-all, including ambiguous failures."""
        path = self.folder / "hybrid.json"
        if path.exists():
            last = _read_json(path, self.config.private)
            previous = datetime.fromisoformat(last["slot"])
            if previous > self.slot:
                raise AdminError(
                    "Время меньше последнего интервала резервного копирования"
                )
            if previous == self.slot:
                if last["stage"] != "complete":
                    raise AdminError(
                        "Результат сохранения за этот интервал не подтверждён"
                    )
                return False
            if last["daily"]:
                self.daily = datetime.fromisoformat(last["daily"])
        elif self.profile == "dj2" and _initial_zip(
            self.config, self.folder, self.cutoff
        ):
            self.daily = self.cutoff
        self._checkpoint("started")
        return True

    def publish(
        self,
        snapshot: Path,
        files: dict,
        stage: Callable[[str], None],
        verify_source: Callable[[], None],
        create_zip: Callable[[], dict],
    ) -> None:
        """Confirm each destination separately, with the daily ZIP first when due."""
        failed = []
        # Credit the previous 04:00 policy for its calendar day. Moving
        # the cutoff must not publish a second ZIP or rotate one extra ID.
        if self.profile != "cte2" and (
            not self.daily
            or self.daily.astimezone(MOSCOW).date()
            < self.cutoff.astimezone(MOSCOW).date()
        ):
            try:
                result = create_zip()
                self._record(
                    "latest.json", "complete", snapshot=result["id"], reason="daily"
                )
                self.daily = self.cutoff
                self._checkpoint("started")
            except (
                OSError,
                ValueError,
                RuntimeError,
                KeyError,
                zipfile.BadZipFile,
            ) as exc:
                failed.append("daily")
                print(
                    f"Daily {self.profile} ZIP failed ({type(exc).__name__})",
                    file=sys.stderr,
                )
        stage("restic")
        try:
            verify_source()
            if self.profile == "dj2":
                result = publish_restic(self.folder, snapshot, files)
            else:
                from omk.backups.dj2_restic import publish  # noqa: PLC0415

                result = publish(
                    self.folder / "restic", snapshot, files, profile=self.profile
                )
            self._record(
                "restic-latest.json",
                "complete",
                snapshot=result["id"],
                count=result["count"],
                keep=result.get("keep", 13),
                capacity=result.get("capacity"),
                bytes=result["bytes"],
                mirror_ready=result.get("mirror_ready", False),
            )
        except (OSError, ValueError, RuntimeError, KeyError, ImportError) as exc:
            failed.append("restic")
            print(
                f"{self.profile} Restic failed ({type(exc).__name__})", file=sys.stderr
            )
        if failed:
            self._checkpoint("failed")
            stage("both" if len(failed) == 2 else failed[0])
            raise AdminError(
                f"Проверены не все запланированные копии {self.profile.upper()}"
            )
        self._checkpoint("complete")

"""Adapter to the same private owner services used by the terminal."""

import argparse
import io
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

from omk.game import project_moderation
from omk.owner.admin import load_operator_config, run_admin
from omk.owner.export_files import ExportFile, backup_file
from omk.owner.owner_access import require_private
from omk.owner.panels import (
    owner_console,
    owner_moderation,
    owner_overview,
    owner_player_stats,
    owner_restrictions,
    owner_tps_history,
    owner_world_reset,
)


class OwnerPanel:
    """Use a private on-host configuration and expose the terminal's typed operations."""

    def __init__(self, path: Path):
        self.path = path
        self.private = load_operator_config(path).private

    def _require_world_reset(self, server):
        config = load_operator_config(self.path)
        if not owner_world_reset.supports(config, server):
            raise ValueError("Операция недоступна на выбранном сервере")

    def overview(self, server=None):
        """Read the configured servers, host metrics and recent operation states."""
        return owner_overview.run(
            self.path, server, include_player_limits=server is not None
        )

    def project_overview(self):
        """Read the measurements for the whole project in one request."""
        return owner_overview.run(
            self.path, include_all=True, include_player_limits=True
        )

    def console(self, server, command, *, confirmed=False):
        """Read an existing console view or flush the explicitly confirmed world."""
        return owner_console.run(self.path, server, command, confirmed=confirmed)

    def history(self, server, window):
        """Read the bounded TPS series for an existing terminal period."""
        return owner_tps_history.run(self.path, server, window)

    def stats(self, server, player):
        """Read the selected player's existing status and play time card."""
        return owner_player_stats.run(self.path, server, player)

    def restrictions(self, server):
        """List active project-level restrictions."""
        return owner_restrictions.run(self.path)

    def moderate(self, server, command, player, duration, reason, profile=None):
        """Execute one confirmed moderation action through the owner backend."""
        if command == "revoke-invite":
            return project_moderation.run(self.path, command, player, confirmed=True)
        if command == "kick":
            return owner_moderation.run(
                self.path, server, command, player, reason=reason, project=True
            )
        if command not in {"ban", "mute", "unban", "unmute"}:
            raise ValueError("Неизвестная команда модерации")
        return project_moderation.run(
            self.path,
            command,
            player,
            duration=duration,
            reason=reason,
            confirmed=True,
            profile=profile,
        )

    def worlds(self, server, dimension=None):
        """Read the world catalog or inspect one selected dimension."""
        self._require_world_reset(server)
        return owner_world_reset.run(
            self.path, server, "inspect", "", catalog=True, dimension=dimension
        )

    def reset(
        self, server, dimension, confirmation, progress: Callable[[str, str], None]
    ):
        """Run or resume a reset bound to the exact inspected state."""
        self._require_world_reset(server)
        if not re.fullmatch(r"[a-f0-9]{64}", confirmation):
            raise ValueError("Неверное подтверждение вайпа")
        return owner_world_reset.run(
            self.path,
            server,
            "run",
            confirmation,
            catalog=True,
            dimension=dimension,
            progress=progress,
        )

    def invite(self):
        """Create a single-use Drasl invitation through the existing audited CLI."""
        return run_admin(
            argparse.Namespace(
                config=self.path,
                admin_action="access",
                access_action="invite",
                show_code=True,
            )
        )

    def reports(self):
        """Browse the existing private client report inbox."""
        return run_admin(
            argparse.Namespace(
                config=self.path,
                admin_action="reports",
                reports_action="browse",
            )
        )

    def export_report(self, report_id):
        """Read only the bounded export of the selected report."""
        if not re.fullmatch(r"[a-f0-9]{32}", report_id):
            raise ValueError("Неверный номер отчёта")
        result = run_admin(
            argparse.Namespace(
                config=self.path,
                admin_action="reports",
                reports_action="export",
                report_id=report_id,
            )
        )
        path = self.private / "report-exports" / f"{report_id}.json"
        if not result["ok"] or result.get("report_file") != str(path):
            raise ValueError("Отчёт недоступен")
        require_private(path.parent, directory=True)
        require_private(path, secret=True)
        with path.open("rb") as file:
            body = file.read(128 * 1024 + 1)
        if len(body) > 128 * 1024:
            raise ValueError("Отчёт превышает допустимый размер")
        return path.name, body

    @contextmanager
    def download(self, kind, *selection) -> Generator[ExportFile]:
        """Stream a crash report or an inventory-selected backup to an owner client."""
        if kind == "report" and len(selection) == 1 and isinstance(selection[0], str):
            name, data = self.export_report(selection[0])
            with io.BytesIO(data) as source:
                yield ExportFile(name, len(data), source)
        elif kind == "backup" and len(selection) == 2:
            with backup_file(load_operator_config(self.path), *selection) as archive:
                yield archive
        else:
            raise ValueError("Unknown owner download")

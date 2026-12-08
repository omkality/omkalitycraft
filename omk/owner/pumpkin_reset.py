"""Adapt managed Pumpkin to the shared confirmed world reset."""

import json
import re
import time
import tomllib
from contextlib import contextmanager

from omk.backups.backup_archive import regular_file
from omk.labs.recovery.recovery_console import ConsoleError
from omk.owner import pumpkin_backup
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cold_world_reset import WorldResetTarget, directory
from omk.owner.game_adapter import player_roster
from omk.owner.reset_playerdata import OVERWORLD, player_edits
from omk.shared.fs import regular

MODE = "pumpkin-dimension"
DIMENSIONS = {
    0: ("overworld", "Верхний мир · полный вайп"),
    -1: ("the_nether", "Нижний мир"),
    1: ("the_end", "Край"),
}
LANDING_REQUEST = ".omk-reset-check-landing"
LANDING_RE = r"(?m)OmkalityCraft verified reset landing: (-?\d+) (-?\d+) (-?\d+)\s*$"


def _world(root):
    settings = root / "pumpkin.toml"
    if not regular(settings, root) or regular_file(settings) > 1024**2:
        raise AdminError("Pumpkin settings are unavailable")
    with settings.open("rb") as stream:
        name = tomllib.load(stream).get("default_level_name")
    if name != "world" or not directory(root / "world"):
        raise AdminError("Pumpkin reset requires the managed world layout")
    return root / "world"


def _utilities(path, root):
    if not regular(path, root) or regular_file(path) > 16 * 1024**2:
        raise AdminError("Pumpkin utilities state is unavailable")
    return json.loads(path.read_bytes())


def _rewritten_utilities(root, dimension):
    folder = root / pumpkin_backup.DATA
    whole_world = dimension == OVERWORLD
    name = dimension.removeprefix("minecraft:")
    for filename, kind in (("homes.json", dict), ("claims.json", list)):
        path = folder / filename
        if not path.exists() and not path.is_symlink():
            continue
        data = _utilities(path, root)
        if not isinstance(data, kind):
            raise AdminError("Invalid Pumpkin utilities inventory")
        if whole_world:
            edited = kind()
        elif kind is dict:
            edited = {
                player: {
                    home: point
                    for home, point in homes.items()
                    if point["world"] not in {dimension, name}
                }
                for player, homes in data.items()
            }
            edited = {player: homes for player, homes in edited.items() if homes}
        else:
            edited = [row for row in data if row[0][0] not in {dimension, name}]
        if edited != data:
            yield path, json.dumps(edited, ensure_ascii=False).encode("utf-8")


class PumpkinResetAdapter:
    """Bind the systemd instance and Pumpkin's dimension and player layout."""

    mode = MODE
    retained = ("datapacks",)

    def __init__(self, config, server):
        self.config = config
        self.server = server
        self.root = config.servers[server]
        self.service = f"omk-pumpkin@{server}.service"

    def worlds(self):
        world = _world(self.root)
        return {
            index: WorldResetTarget(
                f"minecraft:{key}",
                label,
                world if index == 0 else world / "dimensions" / "minecraft" / key,
            )
            for index, (key, label) in DIMENSIONS.items()
        }

    def invocation(self):
        return pumpkin_backup.active_invocation(self.service, self.root)

    @contextmanager
    def stopped(self, invocation, target, *, resume):
        endpoint, secret = game_credential(self.config, self.server)
        try:
            player_roster(endpoint, secret, None)
        except ConsoleError as error:
            raise AdminError("Pumpkin management is not ready for a reset") from error
        request = self.root / LANDING_REQUEST
        partial = target.key != OVERWORLD
        if partial:
            if (request.exists() or request.is_symlink()) and (
                not regular(request, self.root) or request.stat().st_size != 0
            ):
                raise AdminError("Некорректный запрос точки переноса Pumpkin.")
            request.touch(mode=0o644)
        try:
            with pumpkin_backup.stopped(
                self.service, self.root, invocation, resume=resume
            ) as verify:
                yield verify
        finally:
            if partial:
                request.unlink(missing_ok=True)

    def backup(self, verify_stopped):
        return pumpkin_backup.create_stopped(self.config, self.server, verify_stopped)

    def edits(self, target, invocation):
        yield from _rewritten_utilities(self.root, target.key)
        if target.key != OVERWORLD:
            yield from player_edits(
                self.root / "world",
                "players/data",
                target.key,
                lambda: _landing(invocation),
            )

    def ready(self, target, old_invocation):
        endpoint, secret = game_credential(self.config, self.server)
        terrain = self.root / "world/dimensions/minecraft" / target.key.split(":")[1]
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            try:
                if self.invocation() != old_invocation and directory(
                    terrain / "region"
                ):
                    player_roster(endpoint, secret, None)
                    return
            except AdminError, ConsoleError:
                pass
            time.sleep(0.5)
        raise AdminError("Pumpkin did not confirm the regenerated world after restart")


def _landing(invocation):
    lines = pumpkin_backup.invocation_log(invocation)
    matches = re.findall(LANDING_RE, lines)
    if len(matches) == 1:
        x, y, z = (int(value) for value in matches[0])
        if max(abs(x), abs(z)) <= 29_999_900 and -63 <= y <= 318:
            return x, y, z
    raise AdminError("Pumpkin не подтвердил безопасную точку переноса. Вайп отменён.")

"""Adapt a managed Horizon supervisor to the shared confirmed world reset."""

import re
import time
import tomllib
from contextlib import contextmanager

from omk.owner import forge120_landing, horizon_console, hourly_backups
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cold_world_reset import WorldResetTarget, directory, systemctl
from omk.owner.horizon_claim_quota import without_dimension
from omk.owner.reset_playerdata import OVERWORLD, compressed_nbt, player_edits
from omk.shared.fs import regular
from omk.worlds.forge112_regions import value

MODE = "horizon-dimension"
DIMENSIONS = {
    0: ("overworld", "Верхний мир · полный вайп"),
    -1: ("the_nether", "Нижний мир"),
    1: ("the_end", "Край"),
}
STATE = ("LoadState", "WorkingDirectory", "ActiveState", "Result", "InvocationID")


def _world(root):
    path = root / "server.toml"
    if not regular(path, root) or path.stat().st_size > 65536:
        raise AdminError("Настройки сервера Horizon недоступны.")
    with path.open("rb") as stream:
        world = tomllib.load(stream).get("world")
    if not isinstance(world, dict) or world.get("name") != "world":
        raise AdminError("Для вайпа Horizon требуется управляемый каталог world.")
    return root / "world"


def _state(service, root):
    reply = systemctl("show", *[f"--property={key}" for key in STATE], service)
    values = dict(row.split("=", 1) for row in reply.splitlines() if "=" in row)
    if (
        set(values) != set(STATE)
        or values["LoadState"] != "loaded"
        or values["WorkingDirectory"] != str(root)
    ):
        raise AdminError("Служба Horizon не соответствует управляемому каталогу.")
    return values


def _landing(world):
    terrain = world / "dimensions/minecraft/overworld"
    _, root = compressed_nbt(world / "level.dat", world)
    spawn = value(value(root, "Data", 10), "spawn", 10)
    if value(spawn, "dimension", 8) != OVERWORLD:
        raise AdminError("Точка спавна Horizon вне Верхнего мира.")
    position = value(spawn, "pos", 11)
    if len(position) != 3:
        raise AdminError("Формат спавна Horizon изменился.")
    path = terrain / "data/minecraft/world_border.dat"
    border = (0.0, 0.0, 59_999_968.0)
    if path.exists() or path.is_symlink():
        _, settings = compressed_nbt(path, world)
        data = value(settings, "data", 10)
        if value(data, "lerp_time", 4) != 0:
            raise AdminError("Граница мира Horizon перемещается.")
        border = tuple(value(data, key, 6) for key in ("center_x", "center_z", "size"))
    return forge120_landing.find_surface(terrain, position, border)


class HorizonResetAdapter:
    """Bind the owner reset transaction to Horizon's save and service layout."""

    mode = MODE
    retained = ("datapacks",)

    def __init__(self, config, server):
        self.config = config
        self.server = server
        self.root = config.servers[server]
        self.service = f"omk-horizon@{server}.service"

    def worlds(self):
        world = _world(self.root)
        return {
            index: WorldResetTarget(
                f"minecraft:{key}",
                title,
                world if not index else world / "dimensions/minecraft" / key,
            )
            for index, (key, title) in DIMENSIONS.items()
        }

    def invocation(self, *, allow_stopped=False):
        """Identify the running service, optionally accepting a clean stop."""
        state = _state(self.service, self.root)
        if (
            allow_stopped
            and state["ActiveState"] == "inactive"
            and state["Result"] == "success"
        ):
            return None
        invocation = state["InvocationID"]
        if state["ActiveState"] != "active" or not re.fullmatch(
            r"[a-f0-9]{32}", invocation
        ):
            raise AdminError("Horizon должен быть запущен.")
        return invocation

    @contextmanager
    def stopped(self, invocation, target, *, resume):
        if self.invocation() != invocation:
            raise AdminError("Horizon перезапустился после подтверждения.")
        endpoint, token = game_credential(self.config, self.server)
        horizon_console.save(endpoint, token)
        if self.invocation() != invocation:
            raise AdminError("Horizon перезапустился после сохранения.")

        def verify():
            state = _state(self.service, self.root)
            if (
                state["ActiveState"] != "inactive"
                or state["Result"] != "success"
                or state["InvocationID"] not in {"", invocation, "0" * 32}
            ):
                raise AdminError("Штатная остановка Horizon не подтверждена.")

        try:
            systemctl("stop", self.service, timeout=160)
            verify()
            yield verify
        finally:
            if (
                resume()
                and _state(self.service, self.root)["ActiveState"] == "inactive"
            ):
                systemctl("start", self.service, timeout=60)

    def backup(self, verify_stopped):
        folder = hourly_backups._path(self.config, self.server)
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        return hourly_backups._package(
            _world(self.root), folder, lambda _phase: None, verify_stopped
        )

    def edits(self, target, _invocation):
        if target.key != OVERWORLD:
            world = _world(self.root)
            yield from player_edits(
                world,
                "players/data",
                target.key,
                lambda: _landing(world),
                revise=without_dimension,
            )

    def ready(self, target, old_invocation):
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            try:
                if self.invocation() != old_invocation:
                    endpoint, token = game_credential(self.config, self.server)
                    horizon_console.metrics(endpoint, token)
                    if directory(self.root / "world/dimensions/minecraft/overworld"):
                        return
            except OSError, RuntimeError, ValueError:
                pass
            time.sleep(0.5)
        raise AdminError("Horizon не подтвердил готовность нового мира.")

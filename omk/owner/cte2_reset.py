"""Adapt the managed CTE2 Forge container to the shared confirmed world reset."""

import hashlib
import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

from omk.backups.stopped_world_backup import inventory
from omk.labs.recovery.recovery_console import ConsoleError, command, online_players
from omk.owner import admin_backups, forge120_landing, hourly_backups
from omk.owner.admin import AdminError
from omk.owner.admin_maintenance import game_credential
from omk.owner.cold_world_reset import WorldResetTarget, directory, systemctl
from omk.owner.reset_playerdata import OVERWORLD, player_edits
from omk.shared.fs import regular
from omk.shared.profiles import PROJECT_ROOT

MODE = "forge120-dimension"
GAME_UNIT = "omk-cte2-game.service"
GATE_UNITS = ("omk-cte2-214.socket", "omk-cte2-214.service")
VOLUME_PATTERN = re.compile(r"[a-z0-9][a-z0-9_.-]{1,63}")
DIMENSION_PATH = re.compile(r"[a-z0-9_.-]+(?:/[a-z0-9_.-]+){1,5}")


def _properties(root):
    path = root / "server.properties"
    if not regular(path, root) or path.stat().st_size > 65536:
        raise AdminError("Настройки мира CTE2 недоступны.")
    values = dict(
        row.split("=", 1)
        for row in path.read_text(encoding="utf-8").splitlines()
        if "=" in row and not row.startswith("#")
    )
    if values.get("level-name") != "world" or values.get("level-seed", ""):
        raise AdminError("Вайп CTE2 требует стандартного имени мира и случайного сида.")
    return int(values.get("rcon.port", "25575"))


def _owns_mount(data, root):
    return any(
        row["Source"] == str(root)
        and row["Destination"] == "/data"
        and row["Type"] in {"volume", "bind"}
        for row in data["Mounts"]
    )


def _containers(running):
    ids = admin_backups.docker("ps", "-q" if running else "-aq", "--no-trunc").split()
    if len(ids) > 128 or any(not re.fullmatch(r"[a-f0-9]{64}", name) for name in ids):
        raise AdminError("Не удалось проверить список контейнеров CTE2.")
    return (
        json.loads(admin_backups.docker("inspect", "--type", "container", *ids))
        if ids
        else []
    )


def _snapshot(root, rcon_port, published_port):
    matches = [
        data
        for data in _containers(False)
        if _owns_mount(data, root)
        and (data["Config"].get("Labels") or {}).get("com.omkalitycraft.pack") == "cte2"
    ]
    if len(matches) != 1:
        raise AdminError("Не удалось однозначно определить контейнер CTE2.")
    data = matches[0]
    state, host = data["State"], data["HostConfig"]
    expected_port = [{"HostIp": "127.0.0.1", "HostPort": str(published_port)}]
    if (
        any(row["Destination"].startswith("/data/world") for row in data["Mounts"])
        or host.get("PortBindings", {}).get(f"{rcon_port}/tcp") != expected_port
        or host.get("NetworkMode") == "host"
        or state["Status"] not in {"running", "exited"}
        or state["OOMKilled"]
        or state.get("Restarting")
        or state["Paused"]
    ):
        raise AdminError("Контейнер CTE2 отличается от настроенного сервера.")
    active = {
        row["Id"]
        for row in _containers(True)
        if any(mount["Source"] == str(root) for mount in row["Mounts"])
    }
    if active != ({data["Id"]} if state["Running"] else set()):
        raise AdminError("У тома CTE2 обнаружен другой активный процесс.")
    return data["Id"], data["Name"].removeprefix("/"), state


def _active(unit):
    return systemctl("show", "-p", "ActiveState", "--value", unit).strip() == "active"


def _verify_unit(name):
    if not VOLUME_PATTERN.fullmatch(name):
        raise AdminError("Недопустимое имя контейнера CTE2.")
    unit = systemctl("show", "-p", "ExecStart", "-p", "ExecStop", GAME_UNIT)
    expected = (
        f"argv[]=/usr/bin/docker start {name} ;",
        f"argv[]=/usr/bin/docker stop --timeout 120 {name} ;",
    )
    if not all(token in unit for token in expected):
        raise AdminError("Служба CTE2 не управляет выбранным контейнером.")


def _format_dimension(relative):
    text = relative.as_posix()
    if not DIMENSION_PATH.fullmatch(text) or any(
        part in {"", ".", ".."} for part in relative.parts
    ):
        raise AdminError("Некорректный путь к измерению CTE2.")
    return text.replace("/", ":", 1)


def _saved_dimensions(world):
    base = world / "dimensions"
    if not directory(base):
        return
    for folder, directories, _files in os.walk(base):
        directories.sort()
        parent = Path(folder)
        if not {"region", "data"}.intersection(directories):
            continue
        directories.clear()
        if not directory(parent):
            continue
        name = _format_dimension(parent.relative_to(base))
        if name in {OVERWORLD, "minecraft:the_nether", "minecraft:the_end"}:
            raise AdminError(
                "Обнаружен неоднозначный путь к стандартному измерению CTE2."
            )
        index = 2 + int.from_bytes(
            hashlib.sha256(name.encode()).digest()[:4], "big"
        ) % (2**31 - 2)
        yield index, WorldResetTarget(name, name, parent)


class Forge120ResetAdapter:
    """Bind the owner-approved CTE2 Docker, Forge save and local ingress."""

    mode = MODE
    retained = ("serverconfig", "datapacks")

    def __init__(self, config, server):
        self.config = config
        self.server = server
        self.root = config.servers[server]
        self.world = self.root / "world"
        self._closed_gates = ()
        self.endpoint, self.password = game_credential(config, server)

    def worlds(self):
        if not directory(self.world):
            raise AdminError("Сохранение CTE2 недоступно.")
        targets = {
            0: WorldResetTarget(OVERWORLD, "Верхний мир · полный вайп", self.world),
            -1: WorldResetTarget(
                "minecraft:the_nether", "Нижний мир", self.world / "DIM-1"
            ),
            1: WorldResetTarget("minecraft:the_end", "Край", self.world / "DIM1"),
        }
        for index, target in _saved_dimensions(self.world):
            if index in targets or len(targets) >= 64 or len(target.label) > 64:
                raise AdminError(
                    "Не удалось однозначно составить каталог измерений CTE2."
                )
            targets[index] = target
        return targets

    def _snapshot(self):
        return _snapshot(self.root, _properties(self.root), self.endpoint.port)

    def invocation(self, *, allow_stopped=False):
        """Return the active container generation, or a confirmed scheduled skip."""
        container, name, state = self._snapshot()
        _verify_unit(name)
        if (
            allow_stopped
            and state["Running"] is False
            and state["Status"] == "exited"
            and state["ExitCode"] in {0, 143}
        ):
            reply = systemctl(
                "show",
                "-p",
                "LoadState",
                "-p",
                "ActiveState",
                "-p",
                "Result",
                GAME_UNIT,
            )
            if sorted(reply.splitlines()) == [
                "ActiveState=inactive",
                "LoadState=loaded",
                "Result=success",
            ]:
                return None
        if (
            not state["Running"]
            or state["Status"] != "running"
            or not _active(GAME_UNIT)
        ):
            raise AdminError("CTE2 должен быть запущен через управляемую службу.")
        return container, state["StartedAt"]

    def _probe(self, timeout=180):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                online_players(
                    command(self.endpoint, self.password, "list uuids", timeout=4)
                )
                return
            except OSError, ConsoleError:
                time.sleep(1)
        raise AdminError("Forge CTE2 не подтвердил готовность. Игровой вход закрыт.")

    def _checked_dimension(self, dimension):
        reply = command(
            self.endpoint,
            self.password,
            f"execute in {dimension} run time query gametime",
        )
        if not re.fullmatch(r"The time is \d+", reply.strip()):
            raise AdminError(
                "Forge CTE2 не подтвердил доступность выбранного измерения."
            )

    def _restore_world_rules(self):
        path = PROJECT_ROOT / "profiles/server-defaults/cte2-policy.json"
        width = json.loads(path.read_text(encoding="utf-8"))["world_border_blocks"]
        if type(width) is not int or not 1 <= width <= 59_999_968:
            raise AdminError("Некорректный размер границы мира CTE2.")
        command(self.endpoint, self.password, f"worldborder set {width}")
        reply = command(self.endpoint, self.password, "worldborder get")
        if reply.strip().split()[:7] != [
            "The",
            "world",
            "border",
            "is",
            "currently",
            str(width),
            "block(s)",
        ]:
            raise AdminError("Не удалось восстановить границу нового мира CTE2.")
        reply = command(self.endpoint, self.password, "save-all flush", timeout=60)
        if "Saved the game" not in reply:
            raise AdminError("Forge CTE2 не подтвердил сохранение нового мира.")

    @contextmanager
    def stopped(self, invocation, target, *, resume):
        if self.invocation() != invocation:
            raise AdminError("CTE2 перезапустился после подтверждения.")
        self._probe(timeout=5)
        self._checked_dimension(target.key)
        self._closed_gates = tuple(unit for unit in GATE_UNITS if _active(unit))
        installed = False

        def verify():
            current, _, state = self._snapshot()
            if (
                current != invocation[0]
                or state["StartedAt"] != invocation[1]
                or state["Status"] != "exited"
                or state["ExitCode"] not in {0, 143}
                or _active(GAME_UNIT)
                or any(_active(unit) for unit in GATE_UNITS)
            ):
                raise AdminError(
                    "Штатная остановка и закрытие входа CTE2 не подтверждены."
                )

        try:
            if self._closed_gates:
                systemctl("stop", *self._closed_gates, timeout=150)
            systemctl("stop", GAME_UNIT, timeout=150)
            verify()
            logs = admin_backups.docker(
                "logs", "--since", invocation[1], "--tail", "160", invocation[0]
            )
            if "Saving worlds" not in logs or "All dimensions are saved" not in logs:
                raise AdminError("Forge не подтвердил сохранение всех измерений CTE2.")
            yield verify
            installed = True
        finally:
            if resume():
                current, _, state = self._snapshot()
                if current != invocation[0] or state["StartedAt"] != invocation[1]:
                    raise AdminError("Контейнер CTE2 изменился до запуска.")
                if not state["Running"]:
                    systemctl("start", GAME_UNIT, timeout=150)
                if not installed:
                    self._probe()
                    self._open_gate()

    def _open_gate(self):
        if self._closed_gates:
            systemctl("start", *self._closed_gates)

    def backup(self, verify_stopped):
        folder = hourly_backups._path(self.config, self.server)
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        return hourly_backups._package(
            self.world,
            folder,
            lambda _phase: None,
            verify_stopped,
            read_input=inventory,
        )

    def edits(self, target, _invocation):
        if target.key != OVERWORLD:
            yield from player_edits(
                self.world,
                "playerdata",
                target.key,
                lambda: forge120_landing.select(self.world),
            )

    def ready(self, target, old_invocation):
        self._probe()
        invocation = self.invocation()
        if invocation[0] != old_invocation[0] or invocation[1] == old_invocation[1]:
            raise AdminError("CTE2 не подтвердил новый запуск.")
        self._checked_dimension(target.key)
        if target.key == OVERWORLD:
            self._restore_world_rules()
            if not regular(self.world / "level.dat", self.world):
                raise AdminError("Forge CTE2 не подтвердил создание нового мира.")
        self._open_gate()

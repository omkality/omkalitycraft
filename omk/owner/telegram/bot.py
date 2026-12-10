"""Mobile owner menus, private input forms, and single-use confirmations."""

import re
import secrets
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from queue import Empty, SimpleQueue

from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.hourly_backup_schedule import MOSCOW
from omk.owner.panels.owner_moderation import duration_seconds
from omk.owner.telegram.transport import (
    MAX_DOCUMENT_BYTES,
    BotIdentity,
    Telegram,
    TelegramError,
    private_sender,
)

LABELS = {
    "kick": "Кик",
    "ban": "Бан",
    "mute": "Мут",
    "unban": "Снять бан",
    "unmute": "Снять мут",
    "revoke-invite": "Отозвать приглашение",
}
METRICS = {
    "game_players": ("В игре", ""),
    "game_tps": ("TPS", ""),
    "game_mspt": (None, " мс"),
    "host_cpu": ("CPU", "%"),
    "host_ram": ("RAM", "%"),
    "host_disk": ("Диск", "%"),
}
FORGE_TICK = re.compile(
    r"(?:Dim\s+([^\n]*?)\s*|Overall):\s*Mean tick time:\s*"
    r"(\d+(?:\.\d+)?)\s*ms\.\s*Mean TPS:\s*(\d+(?:\.\d+)?)"
)
PROGRESS = {
    "closing": "Закрываем вход",
    "disconnecting": "Отключаем игроков",
    "drained": "Игроки отключены",
    "stopping": "Сохраняем и останавливаем сервер",
    "backup": "Создаём и проверяем резервную копию",
    "preparing": "Готовим новый мир",
    "installing": "Устанавливаем сохранение",
    "starting": "Запускаем сервер",
    "opening": "Открываем игровой вход",
}
WORLD_STAGE = {
    "unconfigured": "Вайп для этого сервера не настроен.",
    "unsupported": "Для этого измерения нужна отдельная процедура.",
    "no-ingress": "Управление игровым входом недоступно.",
    "used-target": "Подготовить следующий вайп не удалось.",
    "apply": "Копия проверена. Операция продолжится с установки нового мира.",
    "start": "Новый мир установлен. Операция продолжится с запуска и проверки.",
    "review": "Нужна проверка предыдущей операции.",
    "complete": "Сервер запущен с новым миром.",
}
WORLD_PREPARE = {
    True: "Сбросятся все измерения, инвентари, достижения и квесты.",
    False: "Сбросится выбранное измерение. Инвентари и общий прогресс сохранятся.",
}
NICK = re.compile(r"[A-Za-z0-9_]{1,16}")
ROSTER_PAGE_SIZE = 10


def clean(text, limit=1800):
    """Bound a plain-text Telegram message and remove control marks."""
    return "".join(
        char
        for char in str(text)[:limit]
        if char == "\n" or unicodedata.category(char)[0] != "C"
    )


def metric_line(metric, player_limit=None):
    """Format one current reading and show the server limit next to its online count."""
    key = metric["key"]
    label, unit = METRICS[key]
    number = metric["value"]
    digits = 0 if key == "game_players" else 1
    if metric["state"] == "fresh" and number is not None:
        value = f"{number:.{digits}f}{unit}"
        if key == "game_players" and player_limit is not None:
            value += f" / {player_limit}"
    else:
        value = {
            "stale": "данные устарели",
            "invalid": "ошибка показания",
        }.get(metric["state"], "нет данных")
    return f"{label} · {value}" if label else value


def tps_lines(report):
    """Format Forge 1.12 and 1.20 rows, including concatenated RCON lines."""
    names = {
        "0 (overworld)": "Основной мир",
        "-1 (the_nether)": "Нижний мир",
        "1 (the_end)": "Край",
        "minecraft:overworld": "Основной мир",
        "minecraft:the_nether": "Нижний мир",
        "minecraft:the_end": "Край",
    }
    overall, dimensions = [], []
    for row in FORGE_TICK.finditer(report):
        source, tick, tps = row.groups()
        if source is None:
            title = "Весь сервер"
        else:
            source = " ".join(source.split())
            identifier = source.split(" ", 1)[0]
            title = names.get(source, names.get(identifier, source))
        target = overall if source is None else dimensions
        target.append(f"{title} · {float(tps):.1f} TPS · {float(tick):.1f} мс")
    return "\n".join(overall + dimensions) or "Замеры по мирам недоступны."


def answer_text(result):
    """Summarize a one-shot operation without assuming success after lost evidence."""
    if result.get("ok") is True:
        lines = [result.get("output") or "Готово."]
        if target := result.get("target_server"):
            lines.append(f"Сервер · {target.upper()}")
        if expires := result.get("expires_at"):
            lines.append(
                "Срок до " + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(expires))
            )
        if servers := result.get("unreachable"):
            lines.append(
                "Обновление ограничений пока не подтверждено на " + ", ".join(servers)
            )
        return "\n".join(lines)
    error = result.get("error")
    if result.get("effect") == "unknown":
        return (
            f"Результат не подтверждён ({error or 'связь'}). Сначала проверь состояние."
        )
    return {
        "owner_busy": "На сервере уже выполняется операция владельца.",
        "state_changed": "Состояние изменилось. Открой раздел заново.",
        "player_offline": "Игрок сейчас вне сервера.",
        "backup_integrity": "Целостность копии не подтверждена. Выбери другой архив.",
        "backup_failed": "Создать проверенную копию не удалось. Команда остановки не отправлена.",
    }.get(error, f"Операция недоступна ({clean(error or 'нет ответа', 160)}).")


@dataclass(frozen=True)
class Button:
    """Bind a button to an operation chosen by the local menu."""

    label: str
    run: Callable[[], None] | None = None
    copy: str | None = None
    url: str | None = None


def button(label, fn, *args):
    """Bind fixed arguments from an owner service or a validated form."""
    return Button(label, partial(fn, *args))


def _pagination(total, page, go, size):
    count = (total + size - 1) // size
    page = min(max(0, page), max(0, count - 1))
    arrows = []
    if page > 0:
        arrows.append(button("←", go, page - 1))
    if page + 1 < count:
        arrows.append(button("→", go, page + 1))
    return page, count, [arrows] if arrows else []


class OwnerBot:
    """Maintain one private, expiring owner menu and at most one running mutation."""

    def __init__(
        self,
        telegram: Telegram,
        identity: BotIdentity,
        backend,
        worker: ThreadPoolExecutor,
        *,
        panel_state=None,
        downloads=None,
    ):
        self.api = telegram
        self.identity = identity
        self.owner = identity.owner_id
        self.backend = backend
        self.worker = worker
        self.selected = None
        self.panel_state = panel_state
        self.downloads = downloads
        self.message_id = panel_state.load() if panel_state is not None else None
        self.buttons = {}
        self.form = None
        self.expires: float | None = None
        self.job = None
        self.job_name = ""
        self.last_result = ""
        self.last_document = None
        self.last_code = None
        self.operation_view = False
        self.operation_dirty = False
        self.progress = SimpleQueue()

    def screen(self, text, rows=(), *, expires=None, form=None, operation_view=False):
        """Render the current screen in the same private panel message."""
        self.clear()
        buttons = {}
        keyboard = []
        for row in rows:
            keyboard_row = []
            for entry in row:
                label = clean(entry.label, 48)
                if entry.copy is not None:
                    keyboard_row.append(
                        {"text": label, "copy_text": {"text": entry.copy}}
                    )
                    continue
                if entry.url is not None:
                    keyboard_row.append({"text": label, "url": entry.url})
                    continue
                key = secrets.token_urlsafe(16)
                buttons[key] = entry.run
                keyboard_row.append({"text": label, "callback_data": key})
            keyboard.append(keyboard_row)
        markup = {"inline_keyboard": keyboard} if keyboard else None
        self._render(clean(text, 1900) or "Нет данных.", markup)
        self.buttons = buttons
        self.form = form
        self.expires = time.monotonic() + expires if expires is not None else None
        self.operation_view = operation_view

    def _render(self, text, markup):
        if self.message_id is not None:
            try:
                self.api.edit(self.owner, self.message_id, text, markup=markup)
                return
            except TelegramError as error:
                if error.reason != "uneditable":
                    raise
        self.message_id = self.api.send(self.owner, text, markup=markup)
        if self.panel_state is not None:
            self.panel_state.save(self.message_id)

    def clear(self):
        """Invalidate the previous keyboard and any unfinished input form."""
        self.buttons.clear()
        self.form = None
        self.expires = None

    def handle(self, update):
        """Authenticate every update before invoking any callback or reading any data."""
        query = update.get("callback_query")
        if isinstance(query, dict):
            self._callback(query)
            return
        message = update.get("message")
        if (
            isinstance(message, dict)
            and private_sender(message, message.get("from")) == self.owner
        ):
            self._message(message)

    def _callback(self, query):
        message = query.get("message")
        if private_sender(message, query.get("from")) != self.owner:
            return
        identity = query.get("id")
        key = query.get("data")
        if not isinstance(identity, str) or not isinstance(key, str):
            return
        with suppress(TelegramError):
            self.api.request("answerCallbackQuery", callback_query_id=identity)
        if (
            self.message_id is None
            or message.get("message_id") != self.message_id
            or (self.expires is not None and time.monotonic() > self.expires)
            or key not in self.buttons
        ):
            # An expired confirmation must not repeat its action when recovering.
            self._invoke(self.operation if self.operation_view else self.menu)
            return
        invoke = self.buttons[key]
        self.clear()
        self._invoke(invoke)

    def _message(self, message):
        text = message.get("text")
        if not isinstance(text, str):
            return
        command = text.partition(" ")[0] if len(text) <= 512 else None
        if command in {"/start", "/menu"}:
            self._open_menu()
        elif command == "/cancel":
            self._invoke(self.menu)
        elif (
            self.form is not None
            and self.expires is not None
            and time.monotonic() <= self.expires
        ):
            if len(text) > 512 or not self._matches_form(
                message.get("reply_to_message")
            ):
                return
            invoke = self.form
            self.clear()
            self._invoke(partial(invoke, text.strip()))
        self._delete_other_message(message.get("message_id"))

    def _open_menu(self):
        # Telegram may still accept edits to a message hidden from the owner.
        previous = self.message_id
        self.message_id = None
        try:
            self._invoke(self.menu)
        finally:
            if self.message_id is None:
                self.message_id = previous
        self._delete_other_message(previous)

    def _matches_form(self, reply):
        if reply is None:
            return True
        origin = reply.get("from") if isinstance(reply, dict) else None
        return (
            isinstance(origin, dict)
            and origin.get("id") == self.identity.bot_id
            and reply.get("message_id") == self.message_id
        )

    def _delete_other_message(self, message_id):
        if (
            self.message_id is None
            or type(message_id) is not int
            or message_id <= 0
            or message_id == self.message_id
        ):
            return
        with suppress(TelegramError):
            self.api.request("deleteMessage", chat_id=self.owner, message_id=message_id)

    def _invoke(self, fn):
        try:
            fn()
        except (OSError, ValueError, KeyError) as error:
            text = str(error) if type(error) is ValueError else "Раздел недоступен."
            self.screen(clean(text, 190), self.back())

    def back(self):
        """Return the common button to the current server's overview."""
        return [[button("Меню", self.menu)]]

    def _selectable(self, rows, page, go, *, size=7, tail=()):
        page, _, nav = _pagination(len(rows), page, go, size)
        return [
            *rows[page * size : (page + 1) * size],
            *nav,
            *tail,
            *self.back(),
        ]

    def text_pages(self, heading, body, page=0, *, tail=(), operation_view=False):
        """Display bounded output without losing later lines on a phone."""
        parts = re.findall(r"[\s\S]{1,1570}", clean(body, 36_000)) or ["Нет данных."]
        redraw = partial(
            self.text_pages, heading, body, tail=tail, operation_view=operation_view
        )
        page, count, nav = _pagination(len(parts), page, redraw, 1)
        indicator = f" ({page + 1}/{count})" if count > 1 else ""
        self.screen(
            f"{heading}{indicator}\n\n{parts[page]}",
            [*nav, *tail, *self.back()],
            operation_view=operation_view,
        )

    def menu(self):
        """Show the whole project and its shared owner actions."""
        value = self.backend.project_overview()
        if not value["ok"] or value["selected_server"] is None:
            self.screen("Обзор проекта недоступен.", [[button("Обновить", self.menu)]])
            return
        self.selected = value["selected_server"]
        lines = ["OmkalityCraft"]
        limits = value.get("player_limits", {})
        for server in value["game_servers"]:
            server_id = server["server_id"]
            game = "  |  ".join(
                metric_line(metric, limits.get(server_id))
                for metric in server["metrics"]
            )
            lines.extend(["", server_id.upper(), game or "Нет показаний."])
        host = [
            metric_line(metric)
            for metric in value["metrics"]
            if metric["key"].startswith("host_")
        ]
        if host:
            lines.extend(["", "Ресурсы VPS", "  |  ".join(host)])
        active = [op for op in value["operations"] if not op["terminal"]]
        if active:
            lines.extend(
                [
                    "",
                    "Текущие операции",
                    *(
                        f"{op['server_id'].upper()} · {op['kind']} · {op['phase']}"
                        for op in active[:4]
                    ),
                ]
            )
        rows = [
            [button("Серверы", self.servers), button("Обновить", self.menu)],
            [
                button("Игроки", self.roster),
                button("Статистика игрока", self.player_menu, "stats"),
            ],
            [
                button(LABELS[action], self.player_menu, action)
                for action in ("kick", "ban", "mute")
            ],
            [button("Баны и муты", self.restrictions)],
            [
                button("Приглашения", self.invites),
                button("Выдать приглашение", self.new_invite),
            ],
            [
                button("Краш-отчёты", self.reports),
                button("Резервные копии", self.backup_servers),
            ],
            [button("Зеркала CDN", self.mirrors)],
        ]
        if self.job is not None or self.last_result:
            rows.append([button("Операция", self.operation)])
        self.screen("\n".join(lines), rows)

    def server_menu(self, server):
        """Open server-specific measurements and world operations."""
        value = self.backend.overview(server)
        if not value["ok"]:
            self.screen("Сервер недоступен.", self.back())
            return
        self.selected = server
        limit = value.get("player_limits", {}).get(server)
        readings = [
            metric_line(metric, limit)
            for metric in value["metrics"]
            if metric["key"].startswith("game_")
        ]
        self.screen(
            "\n".join([f"OmkalityCraft · {server.upper()}", "", *readings]),
            [
                [
                    button(
                        "TPS сервера"
                        if server in {"pumpkin", "horizon"}
                        else "TPS по мирам",
                        self.world_tps,
                        server,
                    ),
                    button("История TPS", self.history, "5m"),
                ],
                [
                    button(
                        "Сохранить мир",
                        self.confirm,
                        f"Сохранить мир {server.upper()}?",
                        partial(self.backend.console, server, "save", confirmed=True),
                    ),
                    button("Вайп мира", self.worlds),
                ],
                [
                    button(
                        "Запустить", self.power_confirmation, server, "server-start"
                    ),
                    button(
                        "Остановить", self.power_confirmation, server, "server-stop"
                    ),
                ],
                [
                    button("К серверам", self.servers),
                    button("Обновить", self.server_menu, server),
                ],
                *self.back(),
            ],
        )

    def power_confirmation(self, server, command):
        """Confirm the exact server power action inside the existing panel."""
        question = (
            f"Запустить {server.upper()}?"
            if command == "server-start"
            else f"Создать и проверить полную копию, затем остановить {server.upper()}?"
        )
        self.confirm(
            question, partial(self.backend.console, server, command, confirmed=True)
        )

    def servers(self, page=0):
        """Show the servers returned by the existing owner overview."""
        value = self.backend.overview()
        rows = [
            [button(server.upper(), self.server_menu, server)]
            for server in value["server_ids"]
        ]
        self.screen(
            "Выбери сервер." if rows else "Список серверов недоступен.",
            self._selectable(rows, page, self.servers),
        )

    def roster(self, page=0, *, snapshot=None):
        """Page over complete player rows from one roster snapshot."""
        heading = "Игроки проекта"
        if snapshot is None:
            result = self.backend.console(self.selected, "roster")
            if not result["ok"]:
                self.screen(
                    f"{heading}\n\n{answer_text(result)}",
                    [[button("Обновить", self.roster, page)], *self.back()],
                )
                return
            snapshot = result["output"]
        note, separator, output = snapshot.partition("\n\n")
        players = (output if separator else note).splitlines()
        redraw = partial(self.roster, snapshot=snapshot)
        size = ROSTER_PAGE_SIZE
        page, count, nav = _pagination(len(players), page, redraw, size)
        lines = players[page * size : (page + 1) * size]
        title = f"{heading}\nСтраница {page + 1} из {count}" if count > 1 else heading
        if separator:
            lines.insert(0, note)
        self.screen(
            "\n\n".join((title, "\n".join(lines) or "В списке пока нет игроков.")),
            [*nav, [button("Обновить", self.roster, page)], *self.back()],
        )

    def world_tps(self, server):
        """Show loaded dimensions and the whole server's tick time."""
        result = self.backend.console(server, "tps")
        title = "TPS сервера" if server in {"pumpkin", "horizon"} else "TPS по мирам"
        self.text_pages(
            f"{title} · {server.upper()}",
            tps_lines(result["output"]) if result["ok"] else answer_text(result),
            tail=[
                [button("Обновить", self.world_tps, server)],
                [button("К серверу", self.server_menu, server)],
            ],
        )

    def history(self, window):
        """Show six timestamped readings across the selected TPS period."""
        data = self.backend.history(self.selected, window)
        points = data["points"]
        seen = [point["tps"] for point in points if point["tps"] is not None]
        if not data["ok"]:
            body = "История TPS недоступна."
        elif not seen:
            body = "За этот период замеров нет."
        else:
            stride = max(1, (len(points) - 1) // 5)
            samples = points[::-stride][:6]
            rows = ["Время по Москве"]
            for point in reversed(samples):
                stamp = datetime.fromtimestamp(point["timestamp"], MOSCOW)
                value = point["tps"]
                label = "нет замера" if value is None else f"{value:.1f} TPS"
                rows.append(f"{stamp:%H:%M:%S} · {label}")
            rows.extend(["", f"Минимум за период · {min(seen):.1f} TPS"])
            body = "\n".join(rows)
        periods = {"5m": "5 мин", "15m": "15 мин", "1h": "1 ч", "3h": "3 ч"}
        self.screen(
            f"История TPS · {self.selected.upper()} · {periods[window]}\n\n{body}",
            [
                [button(label, self.history, key) for key, label in periods.items()],
                [button("К серверу", self.server_menu, self.selected)],
                *self.back(),
            ],
        )

    def mirrors(self):
        """Check the download mirrors through the shared owner service."""
        value = self.backend.console(self.selected, "mirrors")
        self.screen(
            "Зеркала CDN\n\n" + answer_text(value),
            [[button("Обновить", self.mirrors)], *self.back()],
        )

    def backup_servers(self, page=0):
        """Choose storage to inspect from the project-level backup view."""
        value = self.backend.overview()
        rows = [
            [button(server.upper(), self.backups, server)]
            for server in value["server_ids"]
        ]
        self.screen(
            "Резервные копии\n\nВыбери сервер.",
            self._selectable(rows, page, self.backup_servers),
        )

    def backups(self, server):
        """Browse archive dates and sizes, with an explicit manual backup."""
        value = self.backend.console(server, "backups")
        rows = [
            [button(self.backup_label(row), self.backup_details, server, row)]
            for row in value.get("backups") or []
        ]
        title = f"Резервные копии · {server.upper()}"
        confirmation = f"Создать резервную копию {server.upper()}?"
        if server == "pumpkin":
            confirmation += "\n\nPumpkin остановится на время создания копии."
        if not rows:
            title += "\n\n" + answer_text(value)
        self.screen(
            title,
            [
                *rows,
                [
                    button(
                        "Создать копию",
                        self.confirm,
                        confirmation,
                        partial(
                            self.backend.console,
                            server,
                            "backup-create",
                            confirmed=True,
                        ),
                    ),
                    button("Обновить", self.backups, server),
                ],
                [button("К списку серверов", self.backup_servers)],
                *self.back(),
            ],
        )

    @staticmethod
    def backup_label(row):
        stamp = datetime.fromtimestamp(row["time"], MOSCOW)
        return f"{stamp:%d.%m %H:%M} МСК · {row['bytes'] / 1024**2:.1f} МиБ"

    def backup_details(self, server, row, show_path=False):
        """Reveal a long path only on request, and keep it outside the list."""
        path = row["path"]
        rows = [[button("К копиям", self.backups, server)], *self.back()]
        rows.insert(0, [button("Скачать ZIP", self.download_backup, server, row)])
        text = f"Копия · {server.upper()}\n\n{self.backup_label(row)}"
        if show_path:
            text += "\n\n" + path
        elif len(path) <= 256:
            rows.insert(0, [Button("Скопировать путь", copy=path)])
        else:
            rows.insert(
                0, [button("Показать путь", self.backup_details, server, row, True)]
            )
        self.screen(text, rows)

    def prompt(self, text, fn):
        """Open an expiring chat input form inside the owner panel."""
        self.screen(text, [[button("Отмена", self.menu)]], expires=180, form=fn)

    def player_menu(self, command):
        """Choose manual input or the project's existing nickname completion source."""
        self.screen(
            LABELS.get(command, "Статистика игрока"),
            [
                [button("Ввести ник", self.player_form, command)],
                [button("Список игроков", self.player_list, command, "")],
                [
                    button(
                        "Поиск по нику",
                        self.prompt,
                        "Введи часть ника.",
                        lambda value: self.player_list(command, value.casefold()),
                    )
                ],
                *self.back(),
            ],
        )

    def player_list(self, command, fragment, page=0):
        """Page over the same nickname inventory that supplies TUI completion."""
        result = self.backend.console(self.selected, "player-names")
        rows = [
            [button(nick, self.player_form, command, nick)]
            for nick in result["output"].splitlines()
            if NICK.fullmatch(nick) and fragment in nick.casefold()
        ]
        heading = (
            "Выбери игрока."
            if rows
            else "Совпадений нет."
            if result["ok"]
            else "Список игроков недоступен."
        )
        controls = self._selectable(
            rows,
            page,
            partial(self.player_list, command, fragment),
            tail=[[button("Назад", self.player_menu, command)]],
        )
        self.screen(heading, controls)

    def player_form(self, command, chosen=None):
        """Request typed Minecraft player fields for one selected action."""
        server = self.selected
        labels = {
            "stats": "Введи ник игрока.",
            "kick": "Введи ник и при необходимости причину. Пример Nik предупреждение",
            "ban": "Введи ник, срок и при необходимости причину. Пример Nik 10m флуд. Для бессрочного бана укажи perm.",
            "mute": "Введи ник, срок и при необходимости причину. Пример Nik 10m флуд.",
        }
        if chosen is None:
            self.prompt(labels[command], partial(self.player_input, server, command))
        elif command in {"stats", "kick"}:
            self.player_input(server, command, chosen)
        else:
            duration = "Укажи срок и при необходимости причину. Пример 10m флуд."
            if command == "ban":
                duration += " Для бессрочного бана укажи perm."
            self.prompt(
                f"{chosen}\n{duration}",
                lambda value: self.player_input(server, command, f"{chosen} {value}"),
            )

    def player_input(self, server, command, value):
        """Validate player and duration fields before rendering a confirmation."""
        parts = value.split(maxsplit=2 if command in {"ban", "mute"} else 1)
        if not parts or not NICK.fullmatch(parts[0]):
            raise ValueError("Укажи игровой ник длиной до 16 символов.")
        player = parts[0]
        if command == "stats":
            if len(parts) != 1:
                raise ValueError("Для статистики укажи один ник.")
            result = self.backend.stats(server, player)
            self.text_pages(f"{player} · {server.upper()}", answer_text(result))
            return
        duration = ""
        reason = parts[1] if len(parts) == 2 and command == "kick" else ""
        if command in {"ban", "mute"}:
            if len(parts) < 2:
                raise ValueError("Добавь срок, например 10m.")
            duration = parts[1]
            if not (command == "ban" and duration == "perm"):
                try:
                    duration_seconds(duration)
                except ValueError:
                    raise ValueError("Укажи срок от 1s до 365d.") from None
            reason = parts[2] if len(parts) == 3 else ""
        if len(reason) > 128 or clean(reason, 128) != reason or "\n" in reason:
            raise ValueError("Причина должна быть одной строкой до 128 символов.")
        scope = "весь проект"
        description = " · ".join(
            filter(None, (LABELS[command], player, scope, duration, reason))
        )
        self.confirm(
            description,
            partial(self.backend.moderate, server, command, player, duration, reason),
        )

    def restrictions(self, page=0, kind="all", query=""):
        """Search and filter restrictions before choosing an exact profile."""
        result = self.backend.restrictions(self.selected)
        rows = []
        for profile in result["profiles"]:
            ban = (
                profile["permanent"]
                or profile["ban_until"] is not None
                or profile["lock_pending"]
            )
            mute = profile["mute_until"] is not None
            if (
                (kind == "ban" and not ban)
                or (kind == "mute" and not mute)
                or query not in profile["player"].casefold()
            ):
                continue
            rows.append(
                [
                    button(
                        profile["player"]
                        + (" · бан" if ban else "")
                        + (" · мут" if mute else ""),
                        self.restriction,
                        self.selected,
                        profile,
                    )
                ]
            )
        filters = [
            button(label, self.restrictions, 0, key, query)
            for key, label in (("all", "Все"), ("ban", "Баны"), ("mute", "Муты"))
        ]
        find = [
            button(
                "Поиск",
                self.prompt,
                "Введи часть ника.",
                lambda value: self.restrictions(0, kind, value.casefold()),
            )
        ]
        heading = "Ограничения проекта"
        if not result["ok"]:
            heading += "\nСписок недоступен."
        elif not rows:
            heading += "\nСовпадений нет."
        self.screen(
            heading,
            self._selectable(
                rows,
                page,
                partial(self._restriction_page, kind, query),
                tail=[filters, find],
            ),
        )

    def _restriction_page(self, kind, query, page):
        self.restrictions(page, kind, query)

    def restriction(self, server, profile):
        """Show a specific restriction with a removal button bound to its UUID."""
        player = profile["player"]
        identity = profile["profile"]
        lines = [f"{player}\nПрофиль {identity}"]
        rows = []
        for kind in ("ban", "mute"):
            until = profile[f"{kind}_until"]
            permanent = kind == "ban" and (
                profile["permanent"] or profile["lock_pending"]
            )
            if until is None and not permanent:
                continue
            display = (
                time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(until))
                if until
                else "бессрочно"
            )
            lines.append(f"{LABELS[kind]} · {display}")
            action = "un" + kind
            rows.append(
                [
                    button(
                        LABELS[action],
                        self.confirm,
                        f"{LABELS[action]} · {player} · весь проект",
                        partial(
                            self.backend.moderate,
                            server,
                            action,
                            player,
                            "",
                            "",
                            identity,
                        ),
                    )
                ]
            )
        self.screen(
            "\n".join(lines),
            [*rows, [button("К ограничениям", self.restrictions)], *self.back()],
        )

    def invites(self, page=0):
        """List full active invitation codes in the owner's protected chat."""
        value = self.backend.console(self.selected, "invites")
        rows = [
            [
                button(
                    row["date"] + " · " + row["code"][-8:],
                    self.invitation,
                    self.selected,
                    row,
                )
            ]
            for row in value.get("invitations", [])
        ]
        self.screen(
            "Активные приглашения" if rows else answer_text(value),
            self._selectable(
                rows,
                page,
                self.invites,
                tail=[[button("Выдать приглашение", self.new_invite)]],
            ),
        )

    def invitation(self, server, row):
        """Show the active code and bind revocation to its issuing reference."""
        description = f"Отозвать приглашение от {row['date']} · …{row['code'][-8:]}?"
        action = partial(
            self.backend.moderate, server, "revoke-invite", row["reference"], "", ""
        )
        self.screen(
            f"Одноразовый код\n{row['code']}",
            [
                [Button("Скопировать код", copy=row["code"])],
                [
                    button("Отозвать", self.confirm, description, action),
                    button("К приглашениям", self.invites),
                ],
                *self.back(),
            ],
        )

    def new_invite(self):
        """Ask the owner to confirm issuing one Drasl registration code."""
        self.confirm("Выдать одноразовое приглашение?", self.backend.invite)

    def download_backup(self, server, row):
        """Deliver the selected archive within the Telegram limit or issue a link."""
        path = row["path"]
        if row["bytes"] > MAX_DOCUMENT_BYTES:
            rows = [[button("К копиям", self.backups, server)], *self.back()]
            if self.downloads is None:
                self.screen(
                    "Архив больше 50 МБ. Для него нужна HTTPS-выгрузка с VPS.",
                    rows,
                )
                return
            url = self.downloads.issue(server, path)
            rows.insert(0, [Button("Открыть скачивание", url=url)])
            self.screen(
                f"Копия · {server.upper()}\n\n{self.backup_label(row)}"
                "\nОдно скачивание. Ссылка действует 10 минут.",
                rows,
            )
            return
        self.start_job(
            f"Отправка копии · {server.upper()}",
            partial(self._upload_backup, server, path),
        )

    def _upload_backup(self, server, path):
        try:
            with self.backend.download("backup", server, path) as file:
                self.api.document_stream(self.owner, file)
        except BackupIntegrityError:
            return {"ok": False, "error": "backup_integrity", "effect": "none"}
        return {"ok": True, "output": "ZIP отправлен в этот чат."}

    def reports(self, page=0):
        """Browse existing incident reports before requesting an export."""
        value = self.backend.reports()
        rows = [
            [button(f"{row['name']} · {row['pack']}", self.report, row)]
            for row in value.get("reports", [])
        ]
        text = (
            "Краш-отчёты игроков"
            if rows
            else "Краш-отчётов нет."
            if value["ok"]
            else "Отчёты недоступны."
        )
        self.screen(
            text,
            self._selectable(
                rows, page, self.reports, tail=[[button("Обновить", self.reports)]]
            ),
        )

    def report(self, row):
        """Offer the owner's explicitly selected incident JSON for download."""
        self.screen(
            f"{row['name']} · {row['pack']}\n{row['kind']} · {row['received_at']}",
            [
                [
                    button("Скачать JSON", self.send_report, row["id"]),
                    button("К отчётам", self.reports),
                ],
                *self.back(),
            ],
        )

    def send_report(self, report_id):
        """Send just the selected report through the fixed owner chat."""
        filename, data = self.backend.export_report(report_id)
        self.api.document(self.owner, filename, data)
        self.reports()

    def worlds(self, page=0):
        """List worlds from the server's current reset catalog."""
        result = self.backend.worlds(self.selected)
        rows = [
            [button(world["name"], self.world, self.selected, world["dimension"])]
            for world in result.get("worlds", [])
        ]
        self.screen(
            "Выбери измерение."
            if rows
            else WORLD_STAGE.get(result["stage"], answer_text(result)),
            self._selectable(rows, page, self.worlds),
        )

    def world(self, server, dimension):
        """Bind reset confirmation to this world's freshly inspected state."""
        result = self.backend.worlds(server, dimension)
        world = next(
            (row for row in result.get("worlds", []) if row["dimension"] == dimension),
            None,
        )
        if world is None:
            raise ValueError("Измерение больше недоступно.")
        title = f"{server.upper()} · {world['name']}"
        if result.get("mode") != "forge120-dimension":
            title += f" (DIM{dimension})"
        stage = result["stage"]
        description = WORLD_STAGE.get(stage, WORLD_PREPARE[dimension == 0])
        if (
            result.get("mode")
            in {"pumpkin-dimension", "forge120-dimension", "horizon-dimension"}
            and stage == "prepare"
        ):
            description = world["description"]
            if result["mode"] == "pumpkin-dimension":
                description += "\nДома и приваты затронутых измерений будут удалены."
        diagnostic = result.get("diagnostic", "")
        detail = (
            f"{world['description']}\n\n"
            if not description.startswith(world["description"])
            else ""
        )
        text = f"{title}\n{detail}{description}\n{diagnostic}"
        rows = [[button("К списку миров", self.worlds)], *self.back()]
        if (
            result["ok"]
            and stage in {"prepare", "apply", "start"}
            and result.get("confirmation")
        ):
            description = (
                f"Вайп · {title}\n{description}\n"
                "Сервер отключит игроков и создаст проверенную резервную копию."
            )
            action = partial(
                self.backend.reset,
                server,
                dimension,
                result["confirmation"],
                self.record_progress,
            )
            rows.insert(
                0,
                [
                    button(
                        "Подготовить подтверждение", self.confirm, description, action
                    )
                ],
            )
        self.screen(text, rows)

    def confirm(self, description, action):
        """Issue a single-use two-minute confirmation for the exact operation."""
        self.screen(
            description,
            [
                [
                    button("Подтвердить", self.start_job, description, action),
                    button("Отмена", self.menu),
                ]
            ],
            expires=120,
        )

    def start_job(self, description, action):
        """Start the confirmed operation once, without retrying failures."""
        if self.job is not None:
            self.screen("Дождись результата текущей операции.", self.back())
            return
        self.job_name = description.split("\n", 1)[0].rstrip("?")
        self.last_result = ""
        self.last_document = None
        self.last_code = None
        self.screen(f"Выполняется · {self.job_name}", self.back(), operation_view=True)
        self.operation_dirty = False
        self.job = self.worker.submit(action)

    def record_progress(self, phase, world):
        """Queue a backend-authoritative wipe phase from the worker thread."""
        if phase in PROGRESS:
            self.progress.put(f"{world} · {PROGRESS[phase]}")

    def operation(self):
        """Show the running action or its most recent receipt."""
        state = (
            f"Выполняется · {self.job_name}" if self.job is not None else self.job_name
        )
        rows = []
        if self.last_document is not None:
            rows.append([button("Скачать отчёт", self._download_operation_report)])
        if self.last_code is not None:
            rows.append([Button("Скопировать код", copy=self.last_code)])
        if self.last_result:
            self.text_pages(state, self.last_result, tail=rows, operation_view=True)
        else:
            self.screen(state, self.back(), operation_view=True)
        self.operation_dirty = False

    def _download_operation_report(self):
        self.api.document(self.owner, "OmkalityCraft-Wipe.log", self.last_document)
        self.operation()

    def flush_work(self):
        """Update work status in the panel without replacing a different open screen."""
        progress = None
        try:
            while True:
                progress = self.progress.get_nowait()
        except Empty:
            pass
        if progress is not None:
            self.last_result = progress
            self.operation_dirty = True
        if self.job is not None and self.job.done():
            self._finish_job()
        if self.operation_dirty and self.operation_view:
            self.operation()

    def _finish_job(self):
        job, self.job = self.job, None
        self.operation_dirty = True
        try:
            result = job.result()
            self.last_result = answer_text(result)
            if result.get("action") == "owner.world-reset":
                self.last_result += "\n" + WORLD_STAGE.get(
                    result["stage"], result["stage"]
                )
                if mark := result.get("backup_snapshot"):
                    self.last_result += "\nРезервная копия · " + mark
                if detail := result.get("diagnostic"):
                    self.last_result += "\n" + clean(detail, 3800)
                    self.last_document = self.last_result.encode("utf-8")
            if result.get("ok") and result.get("single_use") is True:
                self.last_code = result["code"]
                self.last_result = "Одноразовый код\n" + self.last_code
        except Exception:
            self.last_result = (
                "Результат не подтверждён. Сначала проверь состояние сервера."
            )

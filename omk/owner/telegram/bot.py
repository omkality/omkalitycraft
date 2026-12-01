"""Mobile owner menus, private input forms, and single-use confirmations."""

import re
import secrets
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from queue import Empty, SimpleQueue

from omk.owner.panels.owner_moderation import duration_seconds
from omk.owner.telegram.transport import BotIdentity, Telegram, private_sender

LABELS = {
    "kick": "Кик",
    "ban": "Бан",
    "mute": "Мут",
    "unban": "Снять бан",
    "unmute": "Снять мут",
    "revoke-invite": "Отозвать приглашение",
}
METRICS = {
    "game_players": ("Игроки", ""),
    "game_tps": ("TPS", ""),
    "game_mspt": ("MSPT", " мс"),
    "host_cpu": ("CPU", "%"),
    "host_ram": ("RAM", "%"),
    "host_disk": ("Диск", "%"),
}
PROGRESS = {
    "closing": "Закрываем вход",
    "disconnecting": "Отключаем игроков",
    "drained": "Игроки отключены",
    "stopping": "Сохраняем и останавливаем сервер",
    "backup": "Создаём и проверяем резервную копию",
    "preparing": "Готовим новый мир",
    "installing": "Устанавливаем сохранение",
    "starting": "Запускаем Forge",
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


def clean(text, limit=1800):
    """Bound a plain-text Telegram message and remove control marks."""
    return "".join(
        char
        for char in str(text)[:limit]
        if char == "\n" or unicodedata.category(char)[0] != "C"
    )


def answer_text(result):
    """Summarize a one-shot operation without assuming success after lost evidence."""
    if result.get("ok") is True:
        lines = [result.get("output") or "Готово."]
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
    }.get(error, f"Операция недоступна ({clean(error or 'нет ответа', 160)}).")


@dataclass(frozen=True)
class Button:
    """Bind a button to an operation chosen by the local menu."""

    label: str
    run: Callable[[], None] | None = None
    copy: str | None = None


def button(label, fn, *args):
    """Bind fixed arguments from an owner service or a validated form."""
    return Button(label, partial(fn, *args))


class OwnerBot:
    """Maintain one private, expiring owner menu and at most one running mutation."""

    def __init__(
        self,
        telegram: Telegram,
        identity: BotIdentity,
        backend,
        worker: ThreadPoolExecutor,
    ):
        self.api = telegram
        self.identity = identity
        self.owner = identity.owner_id
        self.backend = backend
        self.worker = worker
        self.selected = None
        self.message_id = None
        self.buttons = {}
        self.form = None
        self.expires = 0.0
        self.job = None
        self.job_name = ""
        self.last_result = ""
        self.last_document = None
        self.progress = SimpleQueue()

    def screen(self, text, rows=(), *, expires=600):
        """Replace the active menu and bind buttons to the returned message."""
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
                key = secrets.token_urlsafe(16)
                buttons[key] = entry.run
                keyboard_row.append({"text": label, "callback_data": key})
            keyboard.append(keyboard_row)
        markup = {"inline_keyboard": keyboard} if keyboard else None
        self.message_id = self.api.send(
            self.owner, clean(text, 1900) or "Нет данных.", markup=markup
        )
        self.buttons = buttons
        self.expires = time.monotonic() + expires

    def clear(self):
        """Invalidate the previous keyboard and any unfinished input form."""
        self.buttons.clear()
        self.form = None
        self.message_id = None
        self.expires = 0.0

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
        if (
            self.message_id is None
            or message.get("message_id") != self.message_id
            or time.monotonic() > self.expires
            or key not in self.buttons
        ):
            self.api.request(
                "answerCallbackQuery", callback_query_id=identity, text="Открой /menu"
            )
            return
        invoke = self.buttons[key]
        self.clear()
        self.api.request("answerCallbackQuery", callback_query_id=identity)
        self._invoke(invoke)

    def _message(self, message):
        text = message.get("text")
        if not isinstance(text, str) or len(text) > 512:
            return
        if text.partition(" ")[0] in {"/start", "/menu", "/cancel"}:
            self._invoke(self.menu)
            return
        reply = message.get("reply_to_message")
        if self.form is None or not isinstance(reply, dict):
            return
        origin = reply.get("from")
        if (
            reply.get("message_id") != self.message_id
            or not isinstance(origin, dict)
            or origin.get("id") != self.identity.bot_id
            or time.monotonic() > self.expires
        ):
            return
        invoke = self.form
        self.clear()
        self._invoke(partial(invoke, text.strip()))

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
        count = (len(rows) + size - 1) // size
        page = min(max(0, page), max(0, count - 1))
        nav = []
        if page > 0:
            nav.append(button("←", go, page - 1))
        if page + 1 < count:
            nav.append(button("→", go, page + 1))
        return [
            *rows[page * size : (page + 1) * size],
            *([nav] if nav else []),
            *tail,
            *self.back(),
        ]

    def text_pages(self, heading, body, page=0, *, tail=()):
        """Display bounded output without losing later lines on a phone."""
        parts = re.findall(r"[\s\S]{1,1570}", clean(body, 36_000)) or ["Нет данных."]
        count = len(parts)
        nav = []
        if page > 0:
            nav.append(
                button(
                    "←", partial(self.text_pages, heading, body, tail=tail), page - 1
                )
            )
        if page + 1 < count:
            nav.append(
                button(
                    "→", partial(self.text_pages, heading, body, tail=tail), page + 1
                )
            )
        indicator = f" ({page + 1}/{count})" if count > 1 else ""
        self.screen(
            f"{heading}{indicator}\n\n{parts[page]}",
            [*([nav] if nav else []), *tail, *self.back()],
        )

    def menu(self, server=None):
        """Show live host and selected server data and the actions available there."""
        self.selected = self.selected if server is None else server
        value = self.backend.overview(self.selected)
        if not value["ok"] and self.selected is not None:
            value = self.backend.overview()
        if not value["ok"] or value["selected_server"] is None:
            self.screen("Обзор сервера недоступен.", [[button("Обновить", self.menu)]])
            return
        server = self.selected = value["selected_server"]
        core = server not in value.get("console_servers", [])
        lines = [f"OmkalityCraft · {server.upper()}"]
        for metric in value["metrics"]:
            label, unit = METRICS[metric["key"]]
            number = metric["value"]
            shown = (
                f"{number:g}{unit}"
                if metric["state"] == "fresh" and number is not None
                else {
                    "stale": "данные устарели",
                    "invalid": "ошибка показания",
                }.get(metric["state"], "нет данных")
            )
            lines.append(f"{label}  {shown}")
        active = [
            op
            for op in value["operations"]
            if op["server_id"] == server and op["terminal"] is False
        ]
        if active:
            lines.extend(f"{op['kind']} · {op['phase']}" for op in active[:4])
        rows = [
            [button("Серверы", self.servers), button("Обновить", self.menu)],
            [
                button("Игроки", self.console, "roster"),
                button("TPS по мирам", self.console, "tps"),
            ],
            [
                button("Сохранить мир", self.save_menu),
                button("Резервные копии", self.console, "backup-status"),
            ],
            [
                button("Краш-отчёты", self.reports),
                button("Статистика игрока", self.player_menu, "stats"),
            ],
            [
                button("Приглашения", self.invites),
                button("Выдать приглашение", self.new_invite),
            ],
        ]
        if core:
            rows.extend(
                [
                    [
                        button("История TPS", self.history, "5m"),
                        button("Баны и муты", self.restrictions),
                    ],
                    [
                        button(LABELS[action], self.player_menu, action)
                        for action in ("kick", "ban", "mute")
                    ],
                    [button("Вайп мира", self.worlds)],
                ]
            )
        if self.job is not None or self.last_result:
            rows.append([button("Операция", self.operation)])
        self.screen("\n".join(lines), rows)

    def servers(self, page=0):
        """Show the servers returned by the existing owner overview."""
        value = self.backend.overview()
        rows = [
            [button(server.upper(), self.menu, server)]
            for server in value["server_ids"]
        ]
        self.screen(
            "Выбери сервер." if rows else "Список серверов недоступен.",
            self._selectable(rows, page, self.servers),
        )

    def console(self, command):
        """Show the roster, per-dimension TPS, or configured backup status."""
        result = self.backend.console(self.selected, command)
        label = {
            "roster": "Игроки",
            "tps": "TPS по мирам",
            "backup-status": "Резервные копии",
        }[command]
        self.text_pages(
            f"{label} · {self.selected.upper()}",
            answer_text(result),
            tail=[[button("Обновить", self.console, command)]],
        )

    def history(self, window):
        """Show the same sampled periods and missing observations as the TUI."""
        data = self.backend.history(self.selected, window)
        values = [point["tps"] for point in data["points"]]
        chart = "".join(
            "·" if point is None else "▁▂▃▄▅▆▇█"[int(point * 7 / 20)]
            for point in values
        )
        seen = [point for point in values if point is not None]
        body = (
            f"{chart}\nМин. {min(seen):.2f} · Последний замер {seen[-1]:.2f}"
            if seen
            else "Нет наблюдений."
        )
        periods = [
            button(label, self.history, key)
            for key, label in (
                ("5m", "5 мин"),
                ("15m", "15 мин"),
                ("1h", "1 ч"),
                ("3h", "3 ч"),
            )
        ]
        self.screen(
            f"История TPS · {self.selected.upper()} · {window}\n\n{body}",
            [periods, *self.back()],
        )

    def save_menu(self, page=0):
        """Choose the exact server to save before requesting confirmation."""
        value = self.backend.overview()
        rows = [
            [
                button(
                    server.upper(),
                    self.confirm,
                    f"Сохранить мир {server.upper()}?",
                    partial(self.backend.console, server, "save", confirmed=True),
                )
            ]
            for server in value["server_ids"]
        ]
        self.screen(
            "Выбери сервер для сохранения.",
            self._selectable(rows, page, self.save_menu),
        )

    def prompt(self, text, fn):
        """Accept only a direct reply to this exact private bot prompt."""
        self.clear()
        self.message_id = self.api.send(self.owner, text, markup={"force_reply": True})
        self.form = fn
        self.expires = time.monotonic() + 180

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
        scope = server.upper() if command == "kick" else "весь проект"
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
            for world in result["worlds"]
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
            (row for row in result["worlds"] if row["dimension"] == dimension), None
        )
        if world is None:
            raise ValueError("Измерение больше недоступно.")
        title = f"{server.upper()} · {world['name']} (DIM{dimension})"
        stage = result["stage"]
        description = WORLD_STAGE.get(stage, WORLD_PREPARE[dimension == 0])
        diagnostic = result.get("diagnostic", "")
        text = f"{title}\n{world['description']}\n\n{description}\n{diagnostic}"
        rows = [[button("К списку миров", self.worlds)], *self.back()]
        if (
            result["ok"]
            and stage in {"prepare", "apply", "start"}
            and result.get("confirmation")
        ):
            description = f"Вайп · {title}\n{description}\nСервер отключит игроков."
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
        self.screen(f"Выполняется · {self.job_name}", self.back())
        self.job = self.worker.submit(action)

    def record_progress(self, phase, world):
        """Queue a backend-authoritative wipe phase from the worker thread."""
        if phase in PROGRESS:
            self.progress.put(f"{world} · {PROGRESS[phase]}")

    def operation(self):
        """Show the running action or its most recent receipt."""
        state = (
            f"Выполняется · {self.job_name}"
            if self.job is not None
            else "Операция завершена."
        )
        rows = (
            []
            if self.last_document is None
            else [
                [
                    button(
                        "Скачать отчёт",
                        self.api.document,
                        self.owner,
                        "OmkalityCraft-Wipe.log",
                        self.last_document,
                    )
                ],
            ]
        )
        self.text_pages(state, self.last_result, tail=rows)

    def flush_work(self):
        """Report progress and completion in the fixed owner's chat."""
        progress = None
        try:
            while True:
                progress = self.progress.get_nowait()
        except Empty:
            pass
        if self.job is None or not self.job.done():
            if progress is not None:
                self.last_result = progress
                self.api.send(self.owner, clean(progress))
            return
        job, self.job = self.job, None
        markup = None
        try:
            result = job.result()
            self.last_result = answer_text(result)
            if result.get("action") == "owner.world-reset":
                self.last_result += "\nЭтап · " + result["stage"]
                if detail := result.get("diagnostic"):
                    self.last_result += "\n" + clean(detail, 3800)
                    self.last_document = self.last_result.encode("utf-8")
            if result.get("ok") and result.get("single_use") is True:
                self.last_result = "Одноразовый код\n" + result["code"]
                markup = {
                    "inline_keyboard": [
                        [
                            {
                                "text": "Скопировать код",
                                "copy_text": {"text": result["code"]},
                            }
                        ]
                    ]
                }
        except Exception:
            self.last_result = (
                "Результат не подтверждён. Сначала проверь состояние сервера."
            )
        text = clean(self.last_result, 1600)
        self.api.send(self.owner, f"{self.job_name}\n\n{text}", markup=markup)

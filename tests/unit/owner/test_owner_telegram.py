"""Tests for the external owner-access boundary and the TUI action bindings."""

import io
import json
import time
from concurrent.futures import Future
from unittest.mock import Mock, call

import pytest

from omk.owner.admin import AdminError, _write_private
from omk.owner.telegram.__main__ import pair, stored_identity
from omk.owner.telegram.backend import OwnerPanel
from omk.owner.telegram.bot import OwnerBot
from omk.owner.telegram.panel import PanelState
from omk.owner.telegram.socket_panel import SocketPanel, serve_request
from omk.owner.telegram.transport import BotIdentity, Telegram, TelegramError
from tests.fixtures.unit.owner.operator_commands import config
from tests.fixtures.unit.owner.telegram import (
    BOT,
    OUTSIDER,
    OWNER,
    chat_fixture,  # noqa: F401
    message,
)

TOKEN = "123456789:fake_fixture_only_not_a_telegram_secret"


@pytest.mark.parametrize(
    "properties",
    [
        {"sender": OUTSIDER, "chat": OUTSIDER},
        {"sender": OWNER, "chat": OUTSIDER},
        {"kind": "group"},
        {"kind": "channel"},
        {"is_bot": True},
        {"sender": float(OWNER)},
    ],
)
def test_only_exact_numeric_private_owner_opens_menu(chat, properties):
    chat.bot.handle({"message": message("/start", **properties)})
    chat.backend.overview.assert_not_called()
    chat.api.send.assert_not_called()
    chat.api.request.assert_not_called()
    chat.text_from_owner("/start")
    assert "DJ2" in chat.text and "В игре · 0" in chat.text


def test_dashboard_and_server_use_one_decimal_and_show_player_capacity(chat):
    measurements = [
        {"key": "game_tps", "state": "fresh", "value": 19.96},
        {"key": "game_mspt", "state": "fresh", "value": 4.83},
        {"key": "game_players", "state": "fresh", "value": 3.0},
    ]
    chat.backend.overview.side_effect = lambda server=None: {
        "ok": True,
        "server_ids": ["dj2", "cte2"],
        "selected_server": server or "dj2",
        "operations": [],
        "metrics": measurements,
        "player_limits": {"dj2": 20, "cte2": 50},
    }

    chat.text_from_owner("/menu")
    assert "DJ2\nTPS · 20.0  |  4.8 мс  |  В игре · 3 / 20" in chat.text
    assert "CTE2\nTPS · 20.0  |  4.8 мс  |  В игре · 3 / 50" in chat.text

    chat.tap("Серверы")
    chat.tap("CTE2")
    assert "TPS · 20.0\n4.8 мс\nВ игре · 3 / 50" in chat.text


def test_menu_command_is_removed_after_rendering(chat):
    chat.text_from_owner("/menu")
    assert chat.api.mock_calls[-1] == call.request(
        "deleteMessage", chat_id=OWNER, message_id=8
    )
    chat.api.send.assert_called_once()


@pytest.mark.parametrize("command", ["/start", "/menu"])
def test_open_command_restores_a_panel_hidden_from_the_owner(chat, tmp_path, command):
    settings, _ = config(tmp_path, auth=False)
    state = PanelState(settings.private, chat.bot.identity)
    chat.bot.panel_state = state
    chat.text_from_owner("/menu")
    hidden = chat.bot.message_id
    # Telegram can accept an edit even after the owner has cleared their history.
    chat.api.edit.side_effect = None
    chat.api.reset_mock()

    restarted = OwnerBot(
        chat.api, chat.bot.identity, chat.backend, chat.bot.worker, panel_state=state
    )
    restarted.handle({"message": message(command)})

    assert restarted.message_id != hidden
    assert state.load() == restarted.message_id
    assert [entry[0] for entry in chat.api.mock_calls] == ["send", "request", "request"]
    assert chat.api.request.call_args_list == [
        call("deleteMessage", chat_id=OWNER, message_id=hidden),
        call("deleteMessage", chat_id=OWNER, message_id=8),
    ]


def test_consumed_form_input_is_removed_after_rendering(chat):
    chat.text_from_owner("/menu")
    chat.tap("Статистика игрока")
    chat.tap("Ввести ник")
    chat.backend.stats.return_value = {"ok": True, "output": "Статистика найдена"}
    chat.api.reset_mock()
    chat.text_from_owner("SyntheticPlayer")
    chat.backend.stats.assert_called_once_with("dj2", "SyntheticPlayer")
    assert "Статистика найдена" in chat.text
    assert [entry[0] for entry in chat.api.mock_calls] == ["edit", "request"]
    chat.api.request.assert_called_once_with(
        "deleteMessage", chat_id=OWNER, message_id=8
    )


def test_stray_owner_text_is_removed_without_changing_the_panel(chat):
    chat.text_from_owner("Sa")
    chat.api.request.assert_not_called()
    chat.text_from_owner("/menu")
    chat.api.reset_mock()
    chat.text_from_owner("Sa")
    chat.api.request.assert_called_once_with(
        "deleteMessage", chat_id=OWNER, message_id=8
    )
    chat.api.edit.assert_not_called()
    chat.api.send.assert_not_called()


def test_failed_render_leaves_owner_input_and_panel_available(chat):
    chat.text_from_owner("/menu")
    anchor = chat.bot.message_id
    chat.api.reset_mock()
    chat.api.send.side_effect = TelegramError(503)
    with pytest.raises(TelegramError):
        chat.text_from_owner("/menu")
    assert chat.bot.message_id == anchor
    chat.api.request.assert_not_called()


def test_cleanup_failure_does_not_break_the_panel(chat):
    chat.api.request.side_effect = TelegramError(400)
    chat.text_from_owner("/menu")
    assert "Игроки" in chat.buttons
    chat.api.request.assert_called_once_with(
        "deleteMessage", chat_id=OWNER, message_id=8
    )


def test_cleanup_leaves_attachments_and_panel_message(chat):
    chat.text_from_owner("/menu")
    chat.api.reset_mock()
    attachment = message(None)
    attachment["document"] = {"file_name": "sample.json"}
    chat.bot.handle({"message": attachment})
    chat.bot.handle(
        {"message": {**message("ignored"), "message_id": chat.bot.message_id}}
    )
    chat.api.request.assert_not_called()


def test_roster_pages_have_ten_complete_player_rows(chat):
    chat.backend.console.return_value = {
        "ok": True,
        "output": "\n".join(f"Player{i:02}  В игре" for i in range(1, 24)),
    }
    chat.text_from_owner("/menu")
    chat.tap("Игроки")
    assert "Страница 1 из 3" in chat.text
    assert "Player01  В игре" in chat.text and "Player10  В игре" in chat.text
    assert "Player11" not in chat.text and "←" not in chat.buttons
    chat.tap("→")
    assert "Страница 2 из 3" in chat.text and "Player11  В игре" in chat.text
    assert "Player10" not in chat.text and "Player21" not in chat.text
    chat.tap("→")
    assert "Страница 3 из 3" in chat.text and "Player23  В игре" in chat.text
    assert "→" not in chat.buttons
    chat.tap("←")
    chat.backend.console.assert_called_once_with("dj2", "roster")
    assert "Страница 2 из 3" in chat.text


def test_navigation_reuses_one_menu_message(chat):
    chat.text_from_owner("/menu")
    anchor = chat.bot.message_id
    chat.tap("Серверы")
    assert chat.bot.message_id == anchor
    chat.tap("CTE2")
    assert "CTE2" in chat.text
    chat.tap("Обновить")
    assert chat.bot.message_id == anchor
    chat.api.send.assert_called_once()
    assert chat.api.edit.call_count == 3


def test_navigation_button_still_works_after_the_panel_has_been_idle(chat, monkeypatch):
    chat.text_from_owner("/menu")
    clock = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: clock + 3600)

    chat.tap("Серверы")

    assert "Выбери сервер" in chat.text
    chat.api.send.assert_called_once()


def test_old_callback_restores_the_panel_after_a_restart(chat, tmp_path):
    settings, _ = config(tmp_path, auth=False)
    state = PanelState(settings.private, chat.bot.identity)
    chat.bot.panel_state = state
    chat.text_from_owner("/menu")
    stale = chat.callback("Игроки")
    restarted = OwnerBot(
        chat.api, chat.bot.identity, chat.backend, chat.bot.worker, panel_state=state
    )
    chat.api.reset_mock()
    chat.api.request.side_effect = TelegramError(400)

    restarted.handle(stale)

    assert "Игроки" in chat.buttons
    assert restarted.message_id == chat.bot.message_id
    chat.api.edit.assert_called_once()
    chat.api.send.assert_not_called()
    chat.backend.console.assert_not_called()


def test_roster_cursor_clamps_and_stale_status_stays_on_each_page(chat):
    note = "Не удалось проверить, кто в игре."
    chat.backend.console.return_value = {
        "ok": True,
        "output": note + "\n\n" + "\n".join(f"Player{i}" for i in range(12)),
    }
    chat.text_from_owner("/menu")
    chat.tap("Игроки")
    assert note in chat.text
    chat.tap("→")
    assert note in chat.text and "Player11" in chat.text
    chat.backend.console.return_value = {"ok": True, "output": "OnlyPlayer  В игре"}
    chat.tap("Обновить")
    assert "OnlyPlayer  В игре" in chat.text and note not in chat.text
    assert not {"←", "→"} & chat.buttons.keys()
    chat.api.send.assert_called_once()


def test_panel_state_reuses_the_message_after_restart(chat, tmp_path):
    settings, _ = config(tmp_path, auth=False)
    state = PanelState(settings.private, chat.bot.identity)
    chat.bot.panel_state = state
    chat.text_from_owner("/menu")
    anchor = chat.bot.message_id
    restarted = OwnerBot(
        chat.api, chat.bot.identity, chat.backend, chat.bot.worker, panel_state=state
    )
    restarted.handle({"message": message("/cancel")})
    assert restarted.message_id == anchor
    assert state.load() == anchor
    assert PanelState(settings.private, BotIdentity(BOT, OUTSIDER)).load() is None
    chat.api.send.assert_called_once()
    chat.api.edit.assert_called_once()


def test_deleted_panel_creates_one_replacement(chat, tmp_path):
    settings, _ = config(tmp_path, auth=False)
    state = PanelState(settings.private, chat.bot.identity)
    chat.bot.panel_state = state
    chat.text_from_owner("/menu")
    first = chat.bot.message_id
    edit = chat.api.edit.side_effect
    chat.api.edit.side_effect = TelegramError(400, reason="uneditable")
    chat.tap("Обновить")
    second = chat.bot.message_id
    assert second != first and state.load() == second
    chat.api.edit.side_effect = edit
    chat.tap("Серверы")
    assert chat.bot.message_id == second
    assert chat.api.send.call_count == 2


def test_edit_failure_does_not_send_an_extra_message(chat):
    chat.text_from_owner("/menu")
    chat.api.edit.side_effect = TelegramError(503)
    with pytest.raises(TelegramError):
        chat.tap("Серверы")
    chat.api.send.assert_called_once()


def test_operation_edits_progress_and_keeps_other_open_screens(chat):
    chat.text_from_owner("/menu")
    anchor = chat.bot.message_id
    pending = Future()
    chat.bot.worker = Mock()
    chat.bot.worker.submit.return_value = pending
    chat.bot.confirm("Синтетическая операция", Mock())
    chat.tap("Подтвердить")
    chat.bot.record_progress("backup", "Тестовый мир")
    chat.bot.flush_work()
    assert chat.bot.message_id == anchor
    assert "Создаём и проверяем резервную копию" in chat.text
    chat.tap("Меню")
    chat.tap("Серверы")

    pending.set_result({"ok": True, "output": "Проверено"})
    chat.bot.flush_work()
    assert "Выбери сервер" in chat.text
    chat.tap("Меню")
    chat.tap("Операция")
    assert "Проверено" in chat.text
    assert chat.bot.message_id == anchor
    chat.api.send.assert_called_once()


def test_project_actions_and_both_server_menus_are_consistent(chat):
    chat.backend.console.return_value = {"ok": True, "output": "Сохранено"}
    chat.text_from_owner("/start")
    assert "DJ2" in chat.text and "CTE2" in chat.text
    assert "Вайп мира" not in chat.buttons
    assert {
        "Кик",
        "Бан",
        "Мут",
        "Выдать приглашение",
        "Краш-отчёты",
    } <= chat.buttons.keys()
    chat.tap("Серверы")
    chat.tap("DJ2")
    dj2_buttons = chat.buttons.keys()
    chat.tap("К серверам")
    chat.tap("CTE2")
    assert dj2_buttons == chat.buttons.keys()
    assert {"Вайп мира", "История TPS"} <= chat.buttons.keys()
    assert "Баны и муты" not in chat.buttons
    chat.api.send.assert_called_once()


def test_server_save_requires_confirmation_and_rejects_replay(chat):
    chat.backend.console.return_value = {"ok": True, "output": "Сохранено"}
    chat.text_from_owner("/start")
    chat.tap("Серверы")
    chat.tap("CTE2")
    chat.tap("Сохранить мир")
    chat.backend.console.assert_not_called()
    assert "Сохранить мир CTE2?" in chat.text
    outsider = chat.callback("Подтвердить", sender=OUTSIDER, chat=OUTSIDER)
    chat.bot.handle(outsider)
    chat.backend.console.assert_not_called()

    stale = chat.callback("Подтвердить")
    chat.bot.expires = -1
    chat.bot.handle(stale)
    chat.backend.console.assert_not_called()
    chat.tap("Серверы")
    chat.tap("CTE2")
    chat.tap("Сохранить мир")
    valid = chat.callback("Подтвердить")
    chat.bot.handle(valid)
    chat.bot.handle(valid)
    chat.done()
    chat.backend.console.assert_called_once_with("cte2", "save", confirmed=True)


def test_dimension_tps_formats_both_forge_response_styles(chat):
    for server, report in [
        (
            "DJ2",
            "Dim  0 (overworld) : Mean tick time: 4.500 ms. Mean TPS: 20.000"
            "Overall: Mean tick time: 5.000 ms. Mean TPS: 20.000",
        ),
        (
            "CTE2",
            "Dim minecraft:overworld (minecraft:overworld): Mean tick time: 4.500 ms. Mean TPS: 20.000\n"
            "Overall: Mean tick time: 5.000 ms. Mean TPS: 20.000",
        ),
    ]:
        chat.backend.console.return_value = {"ok": True, "output": report}
        chat.text_from_owner("/menu")
        chat.tap("Серверы")
        chat.tap(server)
        chat.tap("TPS по мирам")
        assert "Весь сервер · 20.0 TPS · 5.0 мс" in chat.text
        assert "Основной мир · 20.0 TPS · 4.5 мс" in chat.text
        assert "Mean tick" not in chat.text


def test_tps_history_lists_clock_times_and_preserves_gaps_in_one_panel(chat):
    def timeline(server, window):
        assert server == "cte2"
        step = {"5m": 5, "15m": 15}[window]
        return {
            "ok": True,
            "points": [
                {
                    "timestamp": 1_767_225_600 + i * step,
                    "tps": None if i == 24 else 20.0,
                }
                for i in range(61)
            ],
        }

    chat.backend.history.side_effect = timeline
    chat.text_from_owner("/menu")
    chat.tap("Серверы")
    chat.tap("CTE2")
    chat.tap("История TPS")
    assert "03:02:00 · нет замера" in chat.text
    assert "03:05:00 · 20.0 TPS" in chat.text
    chat.tap("15 мин")
    assert "03:06:00 · нет замера" in chat.text
    assert "03:15:00 · 20.0 TPS" in chat.text
    assert "Минимум за период · 20.0 TPS" in chat.text
    chat.api.send.assert_called_once()


@pytest.mark.parametrize(
    "title,command,is_timed",
    [("Кик", "kick", False), ("Бан", "ban", True), ("Мут", "mute", True)],
)
def test_moderation_form_accepts_chat_input_and_requires_confirmation(
    chat, title, command, is_timed
):
    chat.backend.moderate.return_value = {"ok": True}
    chat.text_from_owner("/start")
    chat.tap(title)
    value = "SyntheticUser 10m Проверка" if is_timed else "SyntheticUser Проверка"
    chat.text_from_owner(value)
    chat.tap("Ввести ник")
    chat.bot.handle({"message": message(value, reply=chat.bot.message_id + 1)})
    chat.backend.moderate.assert_not_called()
    assert "Подтвердить" not in chat.buttons
    chat.text_from_owner(value)
    chat.backend.moderate.assert_not_called()
    chat.tap("Подтвердить")
    chat.done()
    chat.backend.moderate.assert_called_once_with(
        "dj2", command, "SyntheticUser", "10m" if is_timed else "", "Проверка"
    )
    chat.api.send.assert_called_once()


def test_restriction_removal_binds_the_game_profile(chat):
    profile = "a" * 32
    chat.backend.restrictions.return_value = {
        "ok": True,
        "profiles": [
            {
                "profile": profile,
                "player": "CaseA",
                "permanent": True,
                "ban_until": None,
                "lock_pending": False,
                "mute_until": None,
            }
        ],
    }
    chat.backend.moderate.return_value = {"ok": True}
    chat.text_from_owner("/start")
    chat.tap("Баны и муты")
    chat.tap("Баны")
    chat.tap("CaseA · бан")
    chat.tap("Снять бан")
    chat.tap("Подтвердить")
    chat.done()
    chat.backend.moderate.assert_called_once_with(
        "dj2", "unban", "CaseA", "", "", profile
    )


def test_invites_stats_and_reports_use_bound_payloads(chat):
    chat.backend.invite.return_value = {
        "ok": True,
        "single_use": True,
        "code": "synthetic-code",
    }
    chat.backend.stats.return_value = {"ok": True, "output": "Игровое время 2 ч"}
    chat.backend.reports.return_value = {
        "ok": True,
        "reports": [
            {
                "id": "a" * 32,
                "name": "First",
                "pack": "dj2",
                "kind": "crash",
                "received_at": "2026-01-01",
            },
        ],
    }
    chat.backend.export_report.return_value = ("synthetic.json", b"{}")
    chat.text_from_owner("/start")
    chat.tap("Выдать приглашение")
    chat.tap("Подтвердить")
    chat.done()
    assert chat.buttons["Скопировать код"]["copy_text"]["text"] == "synthetic-code"
    chat.tap("Меню")
    chat.tap("Статистика игрока")
    chat.tap("Ввести ник")
    chat.text_from_owner("First", reply=True)
    assert "Игровое время 2 ч" in chat.text
    chat.backend.stats.assert_called_once_with("dj2", "First")
    chat.tap("Меню")
    chat.tap("Краш-отчёты")
    chat.tap("First · dj2")
    chat.tap("Скачать JSON")
    chat.backend.export_report.assert_called_once_with("a" * 32)
    chat.api.document.assert_called_once_with(OWNER, "synthetic.json", b"{}")
    chat.api.send.assert_called_once()


def test_world_reset_requires_exact_selected_world_and_one_confirmation(chat):
    chat.backend.worlds.return_value = {
        "ok": True,
        "stage": "prepare",
        "confirmation": "a" * 64,
        "worlds": [
            {"name": "Мир A", "dimension": 42, "description": "Синтетический мир"}
        ],
    }
    chat.backend.reset.return_value = {
        "action": "owner.world-reset",
        "ok": False,
        "error": "state_changed",
        "effect": "none",
        "stage": "review",
    }
    chat.text_from_owner("/start")
    chat.tap("Серверы")
    chat.tap("DJ2")
    chat.tap("Вайп мира")
    chat.tap("Мир A")
    chat.tap("Подготовить подтверждение")
    chat.backend.reset.assert_not_called()
    assert "DJ2 · Мир A (DIM42)" in chat.text
    chat.tap("Подтвердить")
    chat.done()
    chat.backend.reset.assert_called_once_with(
        "dj2", 42, "a" * 64, chat.bot.record_progress
    )
    assert "Состояние изменилось" in chat.text


def test_pumpkin_overworld_confirmation_describes_full_reset(chat):
    chat.backend.worlds.return_value = {
        "mode": "pumpkin-dimension",
        "ok": True,
        "stage": "prepare",
        "confirmation": "a" * 64,
        "worlds": [
            {
                "name": "Верхний мир",
                "dimension": 0,
                "description": "Будут сброшены все измерения",
            }
        ],
    }
    chat.text_from_owner("/start")
    chat.bot.world("pumpkin", 0)
    chat.tap("Подготовить подтверждение")
    assert "Будут сброшены все измерения" in chat.text
    assert "Дома и приваты" in chat.text
    assert "проверенную резервную копию" in chat.text
    chat.backend.reset.assert_not_called()


def test_pairing_requires_private_challenge_and_expected_username(capsys):
    api = Mock(spec=Telegram)
    api.get_bot.return_value = {"id": BOT, "username": "my_bot", "is_bot": True}
    current = int(time.time()) + 1
    api.updates.return_value = [
        {
            "update_id": 1,
            "message": {**message("/start only_here", kind="group"), "date": current},
        },
        {"update_id": 2, "message": {**message("/start other_code"), "date": current}},
        {
            "update_id": 3,
            "message": {**message("/start only_here"), "date": current - 100},
        },
        {"update_id": 4, "message": {**message("/start only_here"), "date": current}},
    ]
    assert pair(api, "MY_BOT", "owner_name", "only_here") == BotIdentity(BOT, OWNER)
    assert capsys.readouterr().out.endswith("/start only_here\n")
    api.updates.assert_called_once_with(0, wait=8, pairing=True)


def test_stored_allowlist_and_real_backend_with_isolated_config(tmp_path):
    settings, path = config(tmp_path, auth=False)
    identity_path = settings.private / "telegram.json"
    with pytest.raises(AdminError):
        stored_identity(settings.private, identity_path)
    _write_private(
        identity_path,
        settings.private,
        {"schema": 1, "owner_id": OWNER, "bot_id": BOT, "token": TOKEN},
    )
    _, identity = stored_identity(settings.private, identity_path)
    assert identity == BotIdentity(BOT, OWNER)
    backend = OwnerPanel(path)
    assert backend.overview()["server_ids"] == ["dj2"]
    assert backend.history("dj2", "15m")["state"] == "disabled"
    assert backend.reports()["reports"] == []
    with pytest.raises(ValueError, match="недоступна"):
        backend.reset("unconfigured", 42, "e" * 64, Mock())


def test_transport_does_not_expose_credential_details(monkeypatch):
    conn = Mock()
    conn.request.side_effect = OSError(TOKEN)
    monkeypatch.setattr("http.client.HTTPSConnection", Mock(return_value=conn))
    with pytest.raises(TelegramError) as raised:
        Telegram(TOKEN).request("getMe")
    assert TOKEN not in str(raised.value)
    assert raised.value.__suppress_context__
    conn.close.assert_called_once()


def test_api_accepts_an_unchanged_edit(monkeypatch):
    request = Mock(
        side_effect=TelegramError.from_response(
            400, {"description": "Bad Request: message is not modified"}
        ),
    )
    api = Telegram(TOKEN)
    monkeypatch.setattr(api, "request", request)
    api.edit(OWNER, 122, "Panel")
    request.assert_called_once_with(
        "editMessageText",
        chat_id=OWNER,
        message_id=122,
        text="Panel",
        entities=[{"type": "bold", "offset": 0, "length": 5}],
        link_preview_options={"is_disabled": True},
        reply_markup={"inline_keyboard": []},
    )


def test_panel_formats_sections_with_utf16_offsets_and_keeps_body_plain(monkeypatch):
    request = Mock(return_value={"message_id": 13})
    api = Telegram(TOKEN)
    monkeypatch.setattr(api, "request", request)
    text = "Панель 📋\n\nMinecraft\nName  В игре · CTE2\n<em>Игрок</em>"
    assert api.send(OWNER, text) == 13
    api.edit(OWNER, 13, text)
    for sent in request.call_args_list:
        assert sent.kwargs["text"] == text and "parse_mode" not in sent.kwargs
        utf16 = text.encode("utf-16-le")
        marked = [
            utf16[entry["offset"] * 2 : (entry["offset"] + entry["length"]) * 2].decode(
                "utf-16-le"
            )
            for entry in sent.kwargs["entities"]
        ]
        assert marked == ["Панель 📋", "Minecraft", "Name"]


@pytest.mark.parametrize("operation", ["__class__", "setup", "_core", "admin", "shell"])
def test_root_socket_accepts_only_terminal_actions(operation):
    backend = Mock(spec=OwnerPanel)
    source = io.BytesIO(
        json.dumps({"operation": operation, "args": [], "kwargs": {}}).encode() + b"\n"
    )
    sink = io.BytesIO()
    serve_request(backend, source, sink)
    assert set(json.loads(sink.getvalue())) == {"error"}
    assert not backend.mock_calls


def test_root_socket_streams_progress_and_returns_the_actual_result(chat):
    def reset(server, dimension, confirmation, *, progress):
        assert (server, dimension, confirmation) == ("dj2", 7, "e" * 64)
        progress("backup", "Test Dimension")
        return {"ok": True, "stage": "complete"}

    chat.backend.reset.side_effect = reset
    result = io.BytesIO()
    request = json.dumps(
        {"operation": "reset", "args": ["dj2", 7, "e" * 64], "kwargs": {}}
    )
    serve_request(chat.backend, io.BytesIO(request.encode() + b"\n"), result)
    result.seek(0)
    progress = Mock()
    assert SocketPanel._result(result, "reset", progress) == {
        "ok": True,
        "stage": "complete",
    }
    progress.assert_called_once_with("backup", "Test Dimension")

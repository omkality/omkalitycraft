"""Tests for the external owner-access boundary and the TUI action bindings."""

import io
import json
import time
from unittest.mock import Mock

import pytest

from omk.owner.admin import AdminError, _write_private
from omk.owner.telegram.__main__ import pair, stored_identity
from omk.owner.telegram.backend import OwnerPanel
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
    chat.text_from_owner("/start")
    assert "DJ2" in chat.text and "Игроки  0" in chat.text


def test_server_capabilities_save_and_callback_replay(chat):
    chat.backend.console.return_value = {"ok": True, "output": "Сохранено"}
    chat.text_from_owner("/start")
    assert "Вайп мира" in chat.buttons
    chat.tap("Серверы")
    chat.tap("CTE2")
    assert "CTE2" in chat.text and "Вайп мира" not in chat.buttons
    assert "История TPS" not in chat.buttons and "Баны и муты" not in chat.buttons

    chat.tap("Сохранить мир")
    chat.tap("CTE2")
    chat.backend.console.assert_not_called()
    assert "Сохранить мир CTE2?" in chat.text
    outsider = chat.callback("Подтвердить", sender=OUTSIDER, chat=OUTSIDER)
    chat.bot.handle(outsider)
    chat.backend.console.assert_not_called()

    stale = chat.callback("Подтвердить")
    chat.bot.expires = -1
    chat.bot.handle(stale)
    chat.backend.console.assert_not_called()
    chat.text_from_owner("/menu")
    chat.tap("Сохранить мир")
    chat.tap("CTE2")
    valid = chat.callback("Подтвердить")
    chat.bot.handle(valid)
    chat.bot.handle(valid)
    chat.done()
    chat.backend.console.assert_called_once_with("cte2", "save", confirmed=True)


@pytest.mark.parametrize(
    "title,command,is_timed",
    [("Кик", "kick", False), ("Бан", "ban", True), ("Мут", "mute", True)],
)
def test_moderation_form_requires_reply_and_confirmation(
    chat, title, command, is_timed
):
    chat.backend.moderate.return_value = {"ok": True}
    chat.text_from_owner("/start")
    chat.tap(title)
    chat.tap("Ввести ник")
    value = "SyntheticUser 10m Проверка" if is_timed else "SyntheticUser Проверка"
    chat.text_from_owner(value)
    chat.backend.moderate.assert_not_called()
    chat.text_from_owner(value, reply=True)
    chat.backend.moderate.assert_not_called()
    chat.tap("Подтвердить")
    chat.done()
    chat.backend.moderate.assert_called_once_with(
        "dj2", command, "SyntheticUser", "10m" if is_timed else "", "Проверка"
    )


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
    chat.text_from_owner("/start")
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

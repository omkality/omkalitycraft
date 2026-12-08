"""Synthetic Bot API messages and an in-process owner chat."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from omk.owner.telegram.backend import OwnerPanel
from omk.owner.telegram.bot import OwnerBot
from omk.owner.telegram.transport import BotIdentity, Telegram

OWNER = 4_294_967_296
BOT = 123456789
OUTSIDER = 4_294_967_297


def message(
    text, *, sender=OWNER, chat=OWNER, kind="private", is_bot=False, reply=None
):
    """Build a Telegram-shaped message independently of activity in a real account."""
    value = {
        "from": {"id": sender, "username": "owner_name", "is_bot": is_bot},
        "chat": {"type": kind, "id": chat},
        "text": text,
        "message_id": 8,
    }
    if reply is not None:
        value["reply_to_message"] = {"message_id": reply, "from": {"id": BOT}}
    return value


class Chat:
    """Exercise the real owner bot with a recording Bot API and no networking."""

    def __init__(self, executor):
        self.api = Mock(spec=Telegram)
        self.api.send.side_effect = self._send
        self.api.edit.side_effect = self._edit
        self.backend = Mock(spec=OwnerPanel)
        self.backend.overview.side_effect = lambda server=None: {
            "ok": True,
            "server_ids": ["dj2", "cte2"],
            "console_servers": ["cte2"],
            "selected_server": server or "dj2",
            "operations": [],
            "metrics": [{"key": "game_players", "state": "fresh", "value": 0.0}],
        }
        self.backend.project_overview.side_effect = lambda: {
            **self.backend.overview(),
            "game_servers": [
                {
                    "server_id": "dj2",
                    "metrics": self.backend.overview("dj2")["metrics"],
                },
                {
                    "server_id": "cte2",
                    "metrics": self.backend.overview("cte2")["metrics"],
                },
            ],
        }
        self.bot = OwnerBot(self.api, BotIdentity(BOT, OWNER), self.backend, executor)
        self.messages = []

    def _send(self, owner, text, *, markup=None):
        assert owner == OWNER
        self.messages.append((text, markup or {}))
        return len(self.messages)

    def _edit(self, owner, message_id, text, *, markup=None):
        assert owner == OWNER
        assert message_id > 0
        self.messages.append((text, markup or {}))

    @property
    def text(self):
        """Return the last outgoing menu or receipt."""
        return self.messages[-1][0]

    @property
    def buttons(self):
        """Find all buttons available on the last outgoing menu."""
        return {
            entry["text"]: entry
            for row in self.messages[-1][1].get("inline_keyboard", [])
            for entry in row
        }

    def text_from_owner(self, text, *, reply=False):
        """Send an ordinary message or a reply to the current bot prompt."""
        bind = self.bot.message_id if reply else None
        self.bot.handle({"message": message(text, reply=bind)})

    def callback(self, label, *, sender=OWNER, chat=OWNER, kind="private"):
        """Return a callback for the last menu and selected button."""
        return {
            "callback_query": {
                "id": "test-callback",
                "from": {"id": sender, "is_bot": False},
                "message": {
                    "chat": {"id": chat, "type": kind},
                    "message_id": self.bot.message_id,
                },
                "data": self.buttons[label]["callback_data"],
            }
        }

    def tap(self, label):
        """Send an owner callback for the current menu."""
        self.bot.handle(self.callback(label))

    def done(self):
        """Wait for the local synthetic action and deliver its receipt."""
        self.bot.job.result(timeout=2)
        self.bot.flush_work()


@pytest.fixture(name="chat")
def chat_fixture():
    """Provide one ephemeral private owner session."""
    with ThreadPoolExecutor(max_workers=1) as executor:
        yield Chat(executor)

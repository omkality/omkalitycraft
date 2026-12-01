"""The fixed Telegram Bot API origin and the private-chat identity boundary."""

import http.client
import json
import re
import secrets
from dataclasses import dataclass

HOST = "api.telegram.org"
MAX_RESPONSE = 2 * 1024 * 1024


class TelegramError(RuntimeError):
    """Report a transport failure without exposing the bot token or API body."""

    def __init__(self, status=0):
        self.status = status
        super().__init__(f"Telegram Bot API unavailable ({status})")


def user_id(value):
    """Validate an exact Telegram user identifier, including identifiers over 32 bits."""
    return type(value) is int and 0 < value < 2**52


def private_sender(message, sender):
    """Return a human sender from their own private chat, or reject the update."""
    if not isinstance(message, dict) or not isinstance(sender, dict):
        return None
    chat = message.get("chat")
    identity = sender.get("id")
    if (
        isinstance(chat, dict)
        and chat.get("type") == "private"
        and user_id(identity)
        and type(chat.get("id")) is int
        and chat["id"] == identity
        and sender.get("is_bot") is False
    ):
        return identity
    return None


@dataclass(frozen=True)
class BotIdentity:
    """Verified Telegram bot and local allowlist identity."""

    bot_id: int
    owner_id: int

    def __post_init__(self):
        if (
            not user_id(self.bot_id)
            or not user_id(self.owner_id)
            or self.bot_id == self.owner_id
        ):
            raise ValueError("Invalid Telegram identities")


class Telegram:
    """Send bounded HTTPS requests without redirects, proxies, or credential logging."""

    def __init__(self, token):
        if not isinstance(token, str) or not re.fullmatch(
            r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", token
        ):
            raise ValueError("Invalid BotFather token")
        self._token = token

    def _call(self, method, data, content_type, *, timeout=15):
        conn = http.client.HTTPSConnection(HOST, timeout=timeout)
        try:
            conn.request(
                "POST",
                f"/bot{self._token}/{method}",
                data,
                {"Content-Type": content_type, "User-Agent": "OmkalityCraft Owner"},
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise TelegramError(response.status)
                body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise TelegramError()
            value = json.loads(body)
            if (
                not isinstance(value, dict)
                or value.get("ok") is not True
                or "result" not in value
            ):
                raise TelegramError()
            return value["result"]
        except OSError, ValueError, http.client.HTTPException:
            raise TelegramError() from None
        finally:
            conn.close()

    def request(self, method, **fields):
        """Return a successful JSON Bot API result."""
        return self._call(method, json.dumps(fields).encode(), "application/json")

    def get_bot(self):
        """Resolve the token's bot identity and ensure long polling is available."""
        bot = self.request("getMe")
        if (
            not isinstance(bot, dict)
            or bot.get("is_bot") is not True
            or not user_id(bot.get("id"))
        ):
            raise TelegramError()
        webhook = self.request("getWebhookInfo")
        if not isinstance(webhook, dict) or webhook.get("url") != "":
            raise TelegramError(409)
        return bot

    def updates(self, offset, *, wait=10, pairing=False):
        """Read a batch of private messages and, for the service, button callbacks."""
        types = ["message"] if pairing else ["message", "callback_query"]
        body = {
            "offset": offset,
            "timeout": wait,
            "limit": 16,
            "allowed_updates": types,
        }
        result = self._call(
            "getUpdates",
            json.dumps(body).encode(),
            "application/json",
            timeout=wait + 8,
        )
        if not isinstance(result, list) or len(result) > 16:
            raise TelegramError()
        for item in result:
            if not isinstance(item, dict) or type(item.get("update_id")) is not int:
                raise TelegramError()
        return result

    def send(self, owner, text, *, markup=None):
        """Send a plain-text owner reply and return the message ID for binding input."""
        fields = {
            "chat_id": owner,
            "text": text,
            "protect_content": True,
            "link_preview_options": {"is_disabled": True},
        }
        if markup is not None:
            fields["reply_markup"] = markup
        result = self.request("sendMessage", **fields)
        if not isinstance(result, dict) or type(result.get("message_id")) is not int:
            raise TelegramError()
        return result["message_id"]

    def document(self, owner, filename, data):
        """Deliver an explicitly requested JSON or text report as a downloadable file."""
        if (
            not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", filename)
            or not isinstance(data, bytes)
            or len(data) > 128 * 1024
        ):
            raise ValueError("Invalid owner document")
        boundary = secrets.token_hex(24)
        payload = (
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'
                f'{owner}\r\n--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode()
            + data
            + f"\r\n--{boundary}--\r\n".encode()
        )
        self._call("sendDocument", payload, f"multipart/form-data; boundary={boundary}")

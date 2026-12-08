"""The fixed Telegram Bot API origin and the private-chat identity boundary."""

import http.client
import io
import json
import re
import secrets
from dataclasses import dataclass
from itertools import chain

from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.export_files import ExportFile

HOST = "api.telegram.org"
MAX_RESPONSE = 2 * 1024 * 1024
MAX_DOCUMENT_BYTES = 50_000_000


class TelegramError(RuntimeError):
    """Report a transport failure without exposing the bot token or API body."""

    def __init__(self, status=0, *, reason=None):
        self.status = status
        self.reason = reason
        super().__init__(f"Telegram Bot API unavailable ({status})")

    @classmethod
    def from_response(cls, status, value):
        """Recognize only error descriptions that determine whether an edit can be retried."""
        description = value.get("description") if isinstance(value, dict) else None
        reason = None
        if status == 400 and isinstance(description, str):
            if description.startswith("Bad Request: message is not modified"):
                reason = "unchanged"
            elif description in {
                "Bad Request: message to edit not found",
                "Bad Request: message can't be edited",
                "Bad Request: MESSAGE_ID_INVALID",
            }:
                reason = "uneditable"
        return cls(status, reason=reason)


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


def _panel_entities(text):
    """Mark up plain text with Telegram's UTF-16 offsets."""
    headings = {
        "Minecraft",
        "Ресурсы VPS",
        "Текущие операции",
        "Время по Москве",
        "Действующие ограничения на проекте",
        "Недавние действия на проекте",
    }
    entities = []
    offset = 0
    for index, line in enumerate(text.split("\n")):
        marker = line
        if index != 0 and line not in headings:
            match = re.match(r"[A-Za-z0-9_]{1,16}(?=  )", line)
            marker = match[0] if match else ""
        length = len(marker.encode("utf-16-le")) // 2
        if length:
            entities.append({"type": "bold", "offset": offset, "length": length})
        if len(entities) == 40:
            break
        offset += len(line.encode("utf-16-le")) // 2 + 1
    return entities


class Telegram:
    """Send bounded HTTPS requests without redirects, proxies, or credential logging."""

    def __init__(self, token):
        if not isinstance(token, str) or not re.fullmatch(
            r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", token
        ):
            raise ValueError("Invalid BotFather token")
        self._token = token

    def _call(self, method, data, content_type, *, timeout=15, length=None):
        conn = http.client.HTTPSConnection(HOST, timeout=timeout)
        try:
            conn.request(
                "POST",
                f"/bot{self._token}/{method}",
                data,
                {
                    "Content-Type": content_type,
                    "User-Agent": "OmkalityCraft Owner",
                    **({"Content-Length": str(length)} if length is not None else {}),
                },
            )
            with conn.getresponse() as response:
                status = response.status
                body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise TelegramError(status)
            try:
                value = json.loads(body)
            except ValueError:
                raise TelegramError(status) from None
            if status != 200:
                raise TelegramError.from_response(status, value)
            if (
                not isinstance(value, dict)
                or value.get("ok") is not True
                or "result" not in value
            ):
                raise TelegramError()
            return value["result"]
        except BackupIntegrityError:
            raise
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
        """Send an owner reply with formatting offsets and return its message ID."""
        fields = {
            "chat_id": owner,
            "text": text,
            "entities": _panel_entities(text),
            "protect_content": True,
            "link_preview_options": {"is_disabled": True},
        }
        if markup is not None:
            fields["reply_markup"] = markup
        result = self.request("sendMessage", **fields)
        if not isinstance(result, dict) or type(result.get("message_id")) is not int:
            raise TelegramError()
        return result["message_id"]

    def edit(self, owner, message_id, text, *, markup=None):
        """Replace one existing owner message and its inline keyboard."""
        try:
            result = self.request(
                "editMessageText",
                chat_id=owner,
                message_id=message_id,
                text=text,
                entities=_panel_entities(text),
                link_preview_options={"is_disabled": True},
                reply_markup=markup or {"inline_keyboard": []},
            )
        except TelegramError as error:
            if error.reason == "unchanged":
                return
            raise
        if (
            not isinstance(result, dict)
            or type(result.get("message_id")) is not int
            or result["message_id"] != message_id
        ):
            raise TelegramError()

    def document(self, owner, filename, data):
        """Deliver an explicitly requested JSON or text report as a downloadable file."""
        if not isinstance(data, bytes) or len(data) > 128 * 1024:
            raise ValueError("Invalid owner document")
        with io.BytesIO(data) as source:
            self.document_stream(owner, ExportFile(filename, len(data), source))

    def document_stream(self, owner, file: ExportFile):
        """Upload an owner file within Telegram's hosted document limit."""
        if not user_id(owner) or file.size > MAX_DOCUMENT_BYTES:
            raise ValueError("Document exceeds the Telegram upload limit")
        boundary = secrets.token_hex(24)
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n'
            f'{owner}\r\n--{boundary}\r\nContent-Disposition: form-data; name="document"; '
            f'filename="{file.filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        self._call(
            "sendDocument",
            chain((head,), file.chunks(), (tail,)),
            f"multipart/form-data; boundary={boundary}",
            length=len(head) + file.size + len(tail),
            timeout=90,
        )

"""Pair and run the Telegram owner bot from an authenticated OS session."""

import argparse
import base64
import getpass
import json
import os
import re
import signal
import sys
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from secrets import token_urlsafe
from threading import Event

from omk.owner.admin import AdminError, _private_path, _read_json, _write_private
from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.owner_access import require_private
from omk.owner.telegram.backend import OwnerPanel
from omk.owner.telegram.bot import OwnerBot
from omk.owner.telegram.downloads import listen
from omk.owner.telegram.panel import PanelState
from omk.owner.telegram.socket_panel import MAX_REQUEST, SocketPanel, serve_request
from omk.owner.telegram.transport import (
    BotIdentity,
    Telegram,
    TelegramError,
    private_sender,
)

FILE = "telegram.json"


def stored_identity(private, path):
    """Load the explicit numeric allowlist and verify its private file permissions."""
    value = _read_json(path, private)
    if set(value) != {"schema", "token", "bot_id", "owner_id"} or value["schema"] != 1:
        raise ValueError("Invalid Telegram owner configuration")
    return Telegram(value["token"]), BotIdentity(value["bot_id"], value["owner_id"])


def _token_from_tty():
    if not sys.stdin.isatty():
        raise ValueError("Use an interactive owner terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Новый токен BotFather (ввод скрыт): ")


def pair(api, bot_username, owner_username, code, *, duration=180):
    """Bind the owner who privately sends this terminal's one-time challenge."""
    bot = api.get_bot()
    if bot.get("username", "").casefold() != bot_username.casefold():
        raise ValueError("Токен выдан для другого бота")
    issued = int(time.time())
    expires = time.monotonic() + duration
    print(f"Открой личный чат @{bot['username']} и отправь /start {code}", flush=True)
    offset = 0
    while time.monotonic() < expires:
        updates = api.updates(offset, wait=8, pairing=True)
        for update in updates:
            offset = max(offset, update["update_id"] + 1)
            message = update.get("message", {})
            sender = message.get("from") if isinstance(message, dict) else None
            owner = private_sender(message, sender)
            if owner is None:
                continue
            if (
                sender.get("username", "").casefold() == owner_username.casefold()
                and type(message.get("date")) is int
                and message["date"] >= issued
                and time.monotonic() < expires
                and message.get("text") == f"/start {code}"
            ):
                return BotIdentity(bot["id"], owner)
    raise ValueError("Привязка не подтверждена за три минуты")


def _provision(args, private, path):
    if args.mode == "pair" and path.exists():
        raise ValueError("Владелец уже привязан. Для нового токена используй rotate.")
    token = _token_from_tty()
    api = Telegram(token)
    if args.mode == "pair":
        identity = pair(api, args.bot_username, args.owner_username, token_urlsafe(24))
    else:
        _, identity = stored_identity(private, path)
        if api.get_bot()["id"] != identity.bot_id:
            raise ValueError("Токен выдан для другого бота")
    _write_private(
        path,
        private,
        {
            "schema": 1,
            "token": token,
            "bot_id": identity.bot_id,
            "owner_id": identity.owner_id,
        },
    )
    print("Сохранена привязка Telegram к числовому ID владельца.", flush=True)


def serve(api, identity, backend, stop, panel_state, *, downloads=None):
    """Run one private polling worker and drain a confirmed operation on shutdown."""
    if api.get_bot()["id"] != identity.bot_id:
        raise ValueError("Токен выдан для другого бота")
    offset = 0
    delay = 1
    print("Telegram owner bot ready.", flush=True)
    with ThreadPoolExecutor(max_workers=1) as worker:
        bot = OwnerBot(
            api, identity, backend, worker, panel_state=panel_state, downloads=downloads
        )
        while not stop.is_set():
            try:
                bot.flush_work()
                for update in api.updates(
                    offset, wait=5 if bot.job is not None else 10
                ):
                    if stop.is_set():
                        break
                    offset = max(offset, update["update_id"] + 1)
                    bot.handle(update)
                delay = 1
            except TelegramError as error:
                if error.status in {401, 403, 409}:
                    raise
                print(
                    f"Telegram owner transport will retry ({error.status}).", flush=True
                )
                stop.wait(delay)
                delay = min(delay * 2, 60)
        if bot.job is not None:
            # The executor waits for the owner service to write its final journal state.
            print("Waiting for the confirmed owner operation.", flush=True)


def _username(value):
    name = value.removeprefix("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", name):
        raise argparse.ArgumentTypeError("Use a Telegram username")
    return name


def _run_bot(api, identity, backend, stop, panel_state):
    origin = os.environ.get("OMK_TELEGRAM_DOWNLOAD_ORIGIN")
    listener = listen(backend, origin) if origin else nullcontext(None)
    with listener as downloads:
        serve(api, identity, backend, stop, panel_state, downloads=downloads)


def download(backend, encoded, output, *, checksum=False):
    """Copy one validated owner stream to the Windows SSH bridge."""
    if len(encoded) > MAX_REQUEST * 4 // 3:
        raise ValueError("Invalid owner download")
    selection = json.loads(base64.b64decode(encoded, validate=True))
    if (
        not isinstance(selection, list)
        or not 2 <= len(selection) <= 3
        or not all(isinstance(part, str) for part in selection)
    ):
        raise ValueError("Invalid owner download")
    started = False
    try:
        with backend.download(*selection) as file:
            if checksum and selection[0] == "backup" and file.sha256 is None:
                raise BackupIntegrityError("Missing backup checksum")
            digest = f" {file.sha256}" if checksum and file.sha256 else ""
            output.write(
                f"OMK-FILE {file.filename} {file.size}{digest}\n".encode("ascii")
            )
            output.flush()
            started = True
            for chunk in file.chunks():
                output.write(chunk)
            output.flush()
    except BackupIntegrityError:
        if checksum and not started:
            output.write(b"OMK-ERROR backup_integrity\n")
            output.flush()
        raise


def main():
    """Expose local pairing, token rotation, and the optional owner service."""
    parser = argparse.ArgumentParser(description=__doc__)
    backend_args = parser.add_mutually_exclusive_group()
    backend_args.add_argument("--config", type=Path)
    backend_args.add_argument("--socket", type=Path)
    parser.add_argument("--access-dir", type=Path)
    modes = parser.add_subparsers(dest="mode", required=True)
    pairing = modes.add_parser(
        "pair", help="Bind a Telegram user from an interactive owner terminal"
    )
    pairing.add_argument("--bot-username", type=_username, required=True)
    pairing.add_argument("--owner-username", type=_username, required=True)
    modes.add_parser(
        "rotate", help="Replace the bot token and retain the allowed numeric ID"
    )
    modes.add_parser("serve", help="Poll Telegram for the explicitly bound user")
    modes.add_parser("broker", help="Serve one local owner socket request")
    transfer = modes.add_parser("download", help="Stream one owner-selected file")
    transfer.add_argument("selection")
    transfer.add_argument("--checksum", action="store_true")
    args = parser.parse_args()
    try:
        backend = OwnerPanel(args.config) if args.config is not None else None
        if args.mode == "broker":
            if backend is None:
                raise ValueError("Configure the local owner backend")
            serve_request(backend, sys.stdin.buffer, sys.stdout.buffer)
            return 0
        if args.mode == "download":
            if args.socket is None:
                raise ValueError("Configure the private owner socket")
            download(
                SocketPanel(args.socket),
                args.selection,
                sys.stdout.buffer,
                checksum=args.checksum,
            )
            return 0
        private = (
            args.access_dir
            if args.access_dir is not None
            else getattr(backend, "private", None)
        )
        if private is None:
            raise ValueError("Configure the private Telegram access directory")
        private = private.absolute()
        if args.mode == "pair":
            private.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_private(private, directory=True)
        path = _private_path(private, FILE)
        if args.mode != "serve":
            _provision(args, private, path)
            return 0
        if args.socket is not None:
            backend = SocketPanel(args.socket)
        if backend is None:
            raise ValueError("Configure the local owner backend")
        api, identity = stored_identity(private, path)
        stop = Event()

        def request_stop(*_):
            stop.set()

        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, request_stop)
        _run_bot(api, identity, backend, stop, PanelState(private, identity))
        return 0
    except (
        AdminError,
        OSError,
        getpass.GetPassWarning,
        ValueError,
        TelegramError,
    ) as error:
        # Never log the Bot API URL, submitted updates, or credentials.
        message = (
            str(error)
            if type(error) in {ValueError, TelegramError}
            else "Проверь приватный конфиг и права владельца."
        )
        print(message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

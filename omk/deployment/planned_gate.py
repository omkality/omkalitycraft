"""Plan the temporary maintenance route for a dedicated DJ2 HAProxy frontend."""

import asyncio
import re
import struct
from contextlib import suppress

from omk.deployment.ingress_template import MAINTENANCE_SOCKET, maintenance_message
from omk.deployment.minecraft_maintenance import _packet
from omk.game.minecraft_status import _read_json_frame, _read_varint, _varint


def closed_route(original: bytes, *, game_port: int) -> bytes:
    """Replace only the single loopback DJ2 backend, retaining frontend limits."""
    if type(game_port) is not int or not 1 <= game_port <= 65535:
        raise ValueError("Invalid game port")
    if len(original) > 65536 or b"\r" in original or b"\0" in original:
        raise ValueError("Unexpected configuration")
    rows = original.rstrip(b"\n").splitlines(keepends=True)
    sections = [row.strip() for row in rows if row and row[:1].isalpha()]
    if sections != [b"global", b"defaults", b"frontend omk_game", b"backend dj2"]:
        raise ValueError("Expected the dedicated DJ2 frontend")
    active = [
        row.strip() for row in rows if row.strip() and not row.strip().startswith(b"#")
    ]
    route = f"server forge 127.0.0.1:{game_port}".encode()
    if (
        active[-3:] != [b"default_backend dj2", b"backend dj2", route]
        or sum(
            row.startswith((b"server ", b"server-template ", b"use_backend "))
            for row in active
        )
        != 1
        or not re.fullmatch(rb"[ \t]+server forge 127\.0\.0\.1:[0-9]+", rows[-1])
    ):
        raise ValueError("Unexpected DJ2 backend")
    rows[-1] = rows[-1].replace(
        route, f"server maintenance unix@{MAINTENANCE_SOCKET}".encode()
    )
    return b"".join(rows) + original[len(original.rstrip(b"\n")) :]


async def _verify(reader, writer, *, login):
    # The login probe may only target the private responder, never a game.
    try:
        hello = b"\0" + _varint(340) + b"\x09localhost" + struct.pack(">H", 25565)
        hello += b"\x02" if login else b"\x01"
        request = b"\x00\x05Probe" if login else b"\x00"
        writer.write(_varint(len(hello)) + hello + _varint(len(request)) + request)
        await writer.drain()
        frame = asyncio.StreamReader()
        frame.feed_data(await _packet(reader, 4096))
        frame.feed_eof()
        if await _read_varint(frame) != 0:
            raise ValueError("Unexpected response packet")
        data = await _read_json_frame(frame, 4096)
        expected = {"text": maintenance_message("maintenance")}
        valid = (
            data == expected
            if login
            else (
                isinstance(data, dict)
                and data.get("description") == expected
                and data.get("players") == {"online": 0, "max": 0}
                and data.get("version") == {"name": "Обслуживание", "protocol": 340}
            )
        )
        if not valid or not frame.at_eof():
            raise ValueError("Maintenance message not confirmed")
    finally:
        writer.close()
        with suppress(OSError):
            await writer.wait_closed()


async def verify_responder(path=MAINTENANCE_SOCKET):
    """Check both server-list and login disconnect texts on a private socket."""
    async with asyncio.timeout(5):
        for login in (False, True):
            reader, writer = await asyncio.open_unix_connection(path)
            await _verify(reader, writer, login=login)


async def verify_closed(host, port):
    """Require the maintenance status on the actual frontend before stopping DJ2."""
    async with asyncio.timeout(3):
        reader, writer = await asyncio.open_connection(host, port)
        await _verify(reader, writer, login=False)

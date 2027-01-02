import json
import socket
import struct
import threading
import time
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from omk.labs.recovery import recovery_console as module
from tests.fixtures.unit.worlds.recovery_console import handshake_fixture  # noqa: F401


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Unknown command",
        "There are 1/20 players online:",
        "There are 0/20 players online:unparsed",
        "There are 2/1 players online:",
    ],
)
def test_inventory_never_treats_unrecognized_or_truncated_output_as_empty(text):
    with pytest.raises(module.ConsoleError):
        module.online_players(text)


def test_inventory_contains_uuid_and_name_and_rejects_duplicates():
    identity = str(uuid4())
    assert module.online_players(
        f"There are 1/20 players online:player ({identity})"
    ) == {identity: "player"}
    assert module.online_players("There are 0/20 players online:") == {}
    with pytest.raises(module.ConsoleError):
        module.online_players(
            f"There are 2/20 players online:player ({identity}), other ({identity})"
        )


@pytest.mark.parametrize(
    "change",
    [{"host": "0.0.0.0"}, {"port": True}, {"port": 65536}, {"adapter": "unknown"}],
)
def test_nonloopback_or_unknown_adapter_rejected(change):
    with pytest.raises(module.ConsoleError):
        module.ConsoleConfig(
            **{"port": 25577, "credential_file": "rcon.json", **change}
        )


def test_drain_selects_exact_uuid_and_counts_pending_connections(monkeypatch):
    first = str(uuid4())
    calls = []
    replies = iter(
        [
            'OMK_RECOVERY_V1 {"schema":1,"pending":true}',
            'OMK_RECOVERY_V1 {"schema":1,"active":1,"pending":1}',
            'OMK_RECOVERY_V1 {"schema":1,"active":0,"pending":0}',
        ]
    )
    monkeypatch.setattr(
        module, "command", lambda _c, _p, text: calls.append(text) or next(replies)
    )
    client = module.RecoveryConsole(module.ConsoleConfig(25577, "rcon.json"), "secret")
    client.ready()
    client.disconnect({first: "target"})
    assert calls == [
        "list omk-recovery version",
        f"list omk-recovery drain {first} target",
        f"list omk-recovery inspect {first} target",
    ]


@pytest.mark.parametrize(
    "response",
    [
        "There are 0/20 players online:",
        "OMK_RECOVERY_ERROR adapter_failure",
        'OMK_RECOVERY_V1 {"schema":1,"pending":false}',
    ],
)
def test_old_or_failed_guard_cannot_pass_preflight(monkeypatch, response):
    monkeypatch.setattr(module, "command", lambda *a: response)
    with pytest.raises(module.ConsoleError):
        module.RecoveryConsole(
            module.ConsoleConfig(25577, "rcon.json"), "secret"
        ).ready()


@pytest.mark.parametrize(
    "value",
    [
        {"schema": True, "active": 0, "pending": 0},
        {"schema": 1, "active": 0, "pending": True},
        {"schema": 1, "active": 0},
        {"schema": 1, "active": -1, "pending": 0},
    ],
)
def test_invalid_connection_counts_never_mean_disconnected(monkeypatch, value):
    monkeypatch.setattr(
        module, "command", lambda *a: "OMK_RECOVERY_V1 " + json.dumps(value)
    )
    with pytest.raises(module.ConsoleError):
        module.RecoveryConsole(
            module.ConsoleConfig(25577, "rcon.json"), "secret"
        ).remaining({str(uuid4()): "target"})


@pytest.mark.parametrize("command", ["stop", "kick @a", "list uuids\nstop"])
def test_unrestricted_commands_never_open_connection(monkeypatch, command):
    monkeypatch.setattr(
        module.socket,
        "create_connection",
        lambda *a, **kw: pytest.fail("connection opened"),
    )
    with pytest.raises(module.ConsoleError):
        module.command(
            module.ConsoleConfig(25577, "rcon.json"), "private-password", command
        )


def test_forge_kick_accepts_cyrillic_but_rejects_format_codes():
    assert module.FORGE_KICK.fullmatch("kick TestPlayer Выход")
    assert not module.FORGE_KICK.fullmatch("kick TestPlayer §cВыход")


def test_actual_loopback_framing_handles_split_packets_and_never_returns_sentinel():
    failures = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def serve():
            try:
                with listener.accept()[0] as stream:
                    stream.settimeout(3)
                    assert module._receive(stream, time.monotonic() + 3) == (
                        1,
                        3,
                        "private-test-password",
                    )
                    stream.sendall(module._packet(1, 2, ""))
                    assert module._receive(stream, time.monotonic() + 3) == (
                        2,
                        2,
                        "list uuids",
                    )
                    # Do not require the client to pipeline an unread next command.
                    stream.sendall(module._packet(2, 0, "There are 0/"))
                    assert module._receive(stream, time.monotonic() + 3) == (
                        3,
                        2,
                        "list uuids",
                    )
                    response = module._packet(
                        2, 0, "20 players online:"
                    ) + module._packet(3, 0, "sentinel body")
                    for part in (response[:3], response[3:17], response[17:]):
                        stream.sendall(part)
            except Exception as error:
                failures.append(error)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        result = module.command(
            module.ConsoleConfig(listener.getsockname()[1], "rcon.json"),
            "private-test-password",
            "list uuids",
        )
        thread.join(timeout=4)
        assert not thread.is_alive() and not failures
        assert module.online_players(result) == {}


@pytest.mark.parametrize("body", [struct.pack("<i", 999999), struct.pack("<i", -1)])
def test_untrusted_frame_length_rejected_without_allocating_payload(body):
    class Stream:
        def settimeout(self, _):
            pass

        def recv(self, _):
            return body

    with pytest.raises(module.ConsoleError):
        module._receive(Stream(), float("inf"))


DJ2_WARN = f"list omk-maintenance warn {'a' * 32} {'b' * 32} 300"


@pytest.mark.parametrize(
    ("text", "attempts"),
    [
        (module.BACKUP_CHAT["started"], 2),
        ("save-all flush", 1),
        ("list uuids", 1),
        (DJ2_WARN, 1),
    ],
)
def test_only_notice_connect_can_retry_before_writing(monkeypatch, text, attempts):
    calls = []

    def refuse(address, *, timeout):
        calls.append(address)
        raise ConnectionRefusedError

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    with pytest.raises(ConnectionRefusedError):
        module.command(
            module.ConsoleConfig(25665, "test.json"), "test-only-password", text
        )
    assert len(calls) == attempts


def test_after_notice_write_disconnect_never_issues_again(monkeypatch):
    attempted = []
    config = module.ConsoleConfig(25665, "test.json")
    client, server = socket.socketpair()

    def connect(*args, **kwargs):
        attempted.append(True)
        return client

    monkeypatch.setattr(socket, "create_connection", connect)
    with server:
        server.sendall(module._packet(1, 2, ""))
        server.shutdown(socket.SHUT_WR)
        with pytest.raises(module.ConsoleError):
            module.command(config, "test-only-password", module.BACKUP_CHAT["complete"])
        assert module._receive(server, time.monotonic() + 2)[1] == 3
        assert (
            module._receive(server, time.monotonic() + 2)[2]
            == module.BACKUP_CHAT["complete"]
        )
    assert len(attempted) == 1


def _requests(peer):
    peer.settimeout(1)
    raw = bytearray()
    while part := peer.recv(4096):
        raw.extend(part)
    packets = []
    while raw:
        size, number, kind = struct.unpack_from("<iii", raw)
        packets.append((number, kind, raw[12 : size + 2].decode()))
        del raw[: size + 4]
    return packets


@pytest.mark.parametrize(
    "text",
    [
        "save-all flush",
        "list uuids",
        *module.BACKUP_CHAT.values(),
        "list omk-maintenance probe",
        "list omk-maintenance operators",
        DJ2_WARN,
    ],
)
def test_dj2_early_eof_reconnects_before_command_only(handshake, text, capsys):
    responses, peers = handshake
    ready = module._packet(1, 2, "")
    responses.extend(
        [b"", ready + module._packet(2, 0, "OK") + module._packet(3, 0, "")]
    )
    cfg = module.ConsoleConfig(25665, "test.json")
    secret = "private-test-password"
    assert module.command(cfg, secret, text) == "OK"
    first, second = map(_requests, peers)
    assert first == [(1, 3, secret)]
    assert second == [*first, (2, 2, text), (3, 2, "list uuids")]
    log = capsys.readouterr().err
    assert "before command" in log and secret not in log and text not in log


@pytest.mark.parametrize("text", ["save-all flush", DJ2_WARN])
def test_dj2_repeated_handshake_eof_stops_after_two_connections(handshake, text):
    responses, peers = handshake
    responses.extend([b"", b""])
    with pytest.raises(module.ConsoleError):
        module.command(
            module.ConsoleConfig(25665, "test.json"),
            "private-test-password",
            text,
        )
    assert len(peers) == 2
    assert all(_requests(peer) == [(1, 3, "private-test-password")] for peer in peers)


@pytest.mark.parametrize(
    ("failure", "allowed"),
    [(BrokenPipeError, True), (ConnectionResetError, True), (TimeoutError, False)],
)
def test_dj2_login_socket_errors(monkeypatch, failure, allowed):
    stream = MagicMock()
    stream.__enter__.return_value = stream
    if failure is BrokenPipeError:
        stream.sendall.side_effect = failure
    else:
        stream.recv.side_effect = failure
    connect = MagicMock(return_value=stream)
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    with pytest.raises(module.ConsoleError if allowed else TimeoutError):
        module.command(
            module.ConsoleConfig(25665, "test.json"),
            "fixture-password",
            "save-all flush",
        )
    assert connect.call_count == stream.sendall.call_count == (2 if allowed else 1)
    assert all(
        call.args == (module._packet(1, 3, "fixture-password"),)
        for call in stream.sendall.call_args_list
    )


def test_dj2_notice_shares_connect_and_login_retry_budget(monkeypatch, handshake):
    responses, peers = handshake
    responses.append(b"")
    connect = socket.create_connection
    attempts = []

    def refuse_first(address, *, timeout):
        attempts.append(address)
        if len(attempts) == 1:
            raise ConnectionRefusedError
        return connect(address, timeout=timeout)

    monkeypatch.setattr(socket, "create_connection", refuse_first)
    with pytest.raises(module.ConsoleError):
        module.command(
            module.ConsoleConfig(25665, "test.json"),
            "fixture-password",
            module.BACKUP_CHAT["started"],
        )
    assert len(attempts) == 2 and len(peers) == 1
    assert _requests(peers[0]) == [(1, 3, "fixture-password")]


@pytest.mark.parametrize("text", ["save-all flush", DJ2_WARN])
@pytest.mark.parametrize(
    ("response", "sent"),
    [
        (module._packet(-1, 2, ""), False),
        (b"\x0a", False),
        (b"\xff" * 4, False),
        (module._packet(1, 0, ""), False),
        (module._packet(1, 2, ""), True),
        (module._packet(1, 2, "") + module._packet(2, 0, "done"), True),
    ],
)
def test_dj2_never_retries_rejected_partial_or_post_dispatch(
    handshake, response, sent, text
):
    responses, peers = handshake
    responses.append(response)
    with pytest.raises(module.ConsoleError):
        module.command(
            module.ConsoleConfig(25665, "test.json"),
            "private-test-password",
            text,
        )
    assert len(peers) == 1
    assert sum(
        kind == 2 and number == 2 for number, kind, _ in _requests(peers[0])
    ) == int(sent)


@pytest.mark.parametrize(
    ("adapter", "text", "timeout"),
    [
        ("forge120-rcon-v1", "save-all flush", 8),
        ("omk-core112-rcon-v1", "forge tps", 8),
        ("omk-core112-rcon-v1", "save-all flush", 1),
        ("omk-core112-rcon-v1", DJ2_WARN, 1),
        ("omk-core112-rcon-v1", "list omk-recovery version", 8),
    ],
)
def test_no_early_retry_for_other_commands_or_short_deadlines(
    handshake, adapter, text, timeout
):
    responses, peers = handshake
    responses.append(b"")
    cfg = module.ConsoleConfig(25665, "test.json", adapter=adapter)
    with pytest.raises(module.ConsoleError):
        module.command(cfg, "private-test-password", text, timeout=timeout)
    assert len(peers) == 1

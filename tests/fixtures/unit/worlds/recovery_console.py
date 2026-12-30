"""Scripted loopback sockets for the owner console and backup tests."""

import socket
import time
from contextlib import ExitStack

import pytest


@pytest.fixture(name="handshake")
def handshake_fixture(monkeypatch):
    """Provide one independent socket per accepted connection, with scripted responses."""
    peers = []
    responses = []
    with ExitStack() as stack:

        def connect(address, *, timeout):
            client, peer = socket.socketpair()
            stack.enter_context(client)
            stack.enter_context(peer)
            peers.append(peer)
            response = responses.pop(0)
            if response:
                peer.sendall(response)
            peer.shutdown(socket.SHUT_WR)
            return client

        monkeypatch.setattr(socket, "create_connection", connect)
        monkeypatch.setattr(time, "sleep", lambda _: None)
        yield responses, peers

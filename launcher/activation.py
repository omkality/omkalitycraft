"""Bring the running desktop launcher back through a per-user Qt socket."""

import getpass
import os
from collections.abc import Callable
from hashlib import blake2s

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def launcher_user() -> str:
    """Use the same account identity for the launcher lock and activation."""
    return str(os.getuid()) if hasattr(os, "getuid") else getpass.getuser().casefold()


def _endpoint() -> str:
    digest = blake2s(launcher_user().encode(), digest_size=12).hexdigest()
    return f"OmkalityCraft-show-{digest}"


def activate_existing() -> bool:
    """Ask the current user's launcher to restore its existing window."""
    socket = QLocalSocket()
    socket.connectToServer(_endpoint())
    if not socket.waitForConnected(250):
        return False
    socket.disconnectFromServer()
    return True


def listen_for_activation(parent: QObject, show_window: Callable[[], None]) -> None:
    """Listen for connections after acquiring the exclusive launcher lock."""
    server = QLocalServer(parent)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    name = _endpoint()
    if not server.listen(name):
        QLocalServer.removeServer(name)
        if not server.listen(name):
            server.deleteLater()
            return

    def restore_window() -> None:
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnectFromServer()
            connection.deleteLater()
        show_window()

    server.newConnection.connect(restore_window)

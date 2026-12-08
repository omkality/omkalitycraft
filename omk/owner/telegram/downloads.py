"""One-use HTTPS downloads for owner backups above Telegram's upload limit."""

import re
import secrets
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import urlsplit

from omk.owner.backup_integrity import BackupIntegrityError

PREFIX = "/owner-download/"
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PORT = 18002
LIFETIME = 600
LANDING = """<!doctype html>
<html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Резервная копия OmkalityCraft</title>
<h1>Резервная копия OmkalityCraft</h1>
<form method="post"><button>Скачать ZIP</button></form></html>
""".encode()


class Downloads:
    """Hold only private, short-lived grants for an explicitly selected archive."""

    def __init__(self, backend, origin):
        url = urlsplit(origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
        ):
            raise ValueError("Owner downloads require a bare HTTPS origin")
        self.backend = backend
        self.origin = origin.rstrip("/")
        self._grants = {}
        self._lock = Lock()
        self.slots = BoundedSemaphore(2)

    def issue(self, server, path):
        """Return a single-use link without placing any archive paths in the URL."""
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._grants = {
                k: grant for k, grant in self._grants.items() if grant[0] > now
            }
            if len(self._grants) >= 16:
                self._grants.pop(next(iter(self._grants)))
            self._grants[token] = (now + LIFETIME, server, path)
        return self.origin + PREFIX + token

    def grant(self, token, *, redeem):
        """Check expiry and atomically redeem an issued token if requested."""
        with self._lock:
            value = self._grants.get(token)
            if value is None:
                return None
            if value[0] <= time.monotonic():
                self._grants.pop(token)
                return None
            if redeem:
                self._grants.pop(token)
            return value[1:]


class Handler(BaseHTTPRequestHandler):
    """Serve only issued tickets on the loopback listener behind the TLS proxy."""

    def log_message(self, *_):
        """Keep download credentials out of access logs."""

    def _send(self, status, size, content_type, *, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        if filename is not None:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.end_headers()

    def _token(self):
        token = self.path.removeprefix(PREFIX)
        return (
            token if self.path.startswith(PREFIX) and TOKEN.fullmatch(token) else None
        )

    def do_GET(self):
        """Show a download button without consuming a previewed link."""
        if self.server.downloads.grant(self._token(), redeem=False) is None:
            self._send(410, 0, "text/plain")
            return
        self._send(200, len(LANDING), "text/html; charset=utf-8")
        self.wfile.write(LANDING)

    def do_POST(self):
        """Send a single selected ZIP once and discard its grant."""
        downloads = self.server.downloads
        if not downloads.slots.acquire(blocking=False):
            self._send(429, 0, "text/plain")
            return
        try:
            selection = downloads.grant(self._token(), redeem=True)
            if selection is None:
                self._send(410, 0, "text/plain")
                return
            started = False
            try:
                with downloads.backend.download("backup", *selection) as file:
                    started = True
                    self._send(
                        200, file.size, "application/zip", filename=file.filename
                    )
                    for chunk in file.chunks():
                        self.wfile.write(chunk)
            except BackupIntegrityError:
                if not started:
                    message = "Целостность копии не подтверждена. Выбери другой архив.".encode()
                    with suppress(OSError):
                        self._send(409, len(message), "text/plain; charset=utf-8")
                        self.wfile.write(message)
            except OSError, ValueError:
                if not started:
                    with suppress(OSError):
                        self._send(410, 0, "text/plain")
        finally:
            downloads.slots.release()


class Server(ThreadingHTTPServer):
    """Serve download requests only on loopback with bounded idle time."""

    def __init__(self, address, downloads):
        self.downloads = downloads
        super().__init__(address, Handler)

    def get_request(self):
        """Close stalled connections instead of holding a file stream forever."""
        connection, address = super().get_request()
        connection.settimeout(45)
        return connection, address

    def handle_error(self, *_):
        """Keep untrusted request paths and download tokens out of service logs."""


@contextmanager
def listen(backend, origin, *, port=PORT) -> Generator[Downloads]:
    """Run the read-only local download listener alongside the private bot."""
    downloads = Downloads(backend, origin)
    with Server(("127.0.0.1", port), downloads) as server:
        thread = Thread(
            target=server.serve_forever, name="owner-downloads", daemon=True
        )
        thread.start()
        try:
            yield downloads
        finally:
            server.shutdown()
            thread.join()

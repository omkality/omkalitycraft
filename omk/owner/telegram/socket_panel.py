"""Owner-only Unix socket transport for a separately privileged backend."""

import base64
import binascii
import json
import os
import socket
import stat
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial

from omk.owner.backup_integrity import BackupIntegrityError
from omk.owner.export_files import ExportFile

OPERATIONS = {
    "overview",
    "project_overview",
    "console",
    "history",
    "stats",
    "restrictions",
    "moderate",
    "worlds",
    "reset",
    "invite",
    "reports",
    "export_report",
    "download",
}
MAX_REQUEST = 4096
MAX_REPLY = 512 * 1024


def _line(value):
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
    )


def _read(stream, limit):
    raw = stream.readline(limit + 1)
    if len(raw) > limit or not raw.endswith(b"\n"):
        raise ValueError("Invalid owner socket message")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Invalid owner socket message")
    return value


def _call(panel, request, emit):
    if set(request) != {"operation", "args", "kwargs"}:
        raise ValueError("Invalid owner socket request")
    operation, args, kw = request["operation"], request["args"], request["kwargs"]
    allowed_kwargs = {"console": "confirmed", "download": "checksum"}
    if (
        not isinstance(operation, str)
        or operation not in OPERATIONS
        or not isinstance(args, list)
        or len(args) > 6
        or any(type(value) not in {str, int, type(None)} for value in args)
        or not isinstance(kw, dict)
        or (
            kw
            and (
                operation not in allowed_kwargs
                or set(kw) != {allowed_kwargs[operation]}
                or type(kw[allowed_kwargs[operation]]) is not bool
            )
        )
    ):
        raise ValueError("Invalid owner socket request")
    if operation == "reset":
        kw["progress"] = lambda phase, world: emit({"progress": [phase, world]})
    if operation == "download":
        return panel.download(*args)
    result = getattr(panel, operation)(*args, **kw)
    if operation == "export_report":
        name, data = result
        return {"filename": name, "data": base64.b64encode(data).decode("ascii")}
    return result


def serve_request(panel, source, sink):
    """Serve one allowlisted operation from a systemd-owned private socket."""

    def emit(value):
        try:
            sink.write(_line(value))
            sink.flush()
        except OSError:
            # Delivery failure must let the existing owner backend finish journaling.
            pass

    streaming = False
    try:
        request = _read(source, MAX_REQUEST)
        result = _call(panel, request, emit)
        if request["operation"] == "download":
            with result as file:
                header = {"file": file.filename, "size": file.size}
                if request["kwargs"].get("checksum"):
                    header["sha256"] = file.sha256
                streaming = True
                sink.write(_line(header))
                sink.flush()
                for chunk in file.chunks():
                    sink.write(chunk)
                sink.flush()
        else:
            emit({"result": result})
    except BackupIntegrityError:
        if not streaming:
            emit({"error": "backup_integrity"})
    except Exception:
        if not streaming:
            emit({"error": "Ответ владельца не получен. Проверь состояние операции."})


class SocketPanel:
    """Call the TUI's privileged backend through a fixed local Unix socket."""

    def __init__(self, path):
        self.path = path

    def _checked_socket(self):
        info = self.path.lstat()
        if (
            not stat.S_ISSOCK(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError("Invalid owner socket permissions")

    @contextmanager
    def _stream(self, operation, args, kw):
        payload = _line({"operation": operation, "args": args, "kwargs": kw})
        if len(payload) > MAX_REQUEST:
            raise ValueError("Запрос превышает допустимый размер.")
        self._checked_socket()
        with socket.socket(socket.AF_UNIX) as conn:
            conn.settimeout(
                3600
                if operation == "reset"
                or (
                    operation == "console"
                    and args[1:2]
                    in {("backup-create",), ("server-start",), ("server-stop",)}
                )
                else 900
                if operation == "download"
                else 330
                if operation == "stats"
                else 150
            )
            conn.connect(str(self.path))
            # A newline completes the request, even when the broker replies and closes immediately.
            conn.sendall(payload)
            with conn.makefile("rb") as stream:
                yield stream

    def _request(self, operation, *args, _progress=None, **kw):
        with self._stream(operation, args, kw) as stream:
            return self._result(stream, operation, _progress)

    @contextmanager
    def download(self, *selection) -> Generator[ExportFile]:
        """Read a typed file header from the private broker and stream the bytes."""
        backup = selection[:1] == ("backup",)
        with self._stream(
            "download", selection, {"checksum": True} if backup else {}
        ) as stream:
            header = _read(stream, MAX_REQUEST)
            if backup and (
                header.get("error") == "backup_integrity" or not header.get("sha256")
            ):
                raise BackupIntegrityError(
                    "Archive or verified-download protocol unavailable"
                )
            fields = {"file", "size", "sha256"} if backup else {"file", "size"}
            if set(header) != fields:
                raise ValueError("Файл больше недоступен. Обнови список.")
            yield ExportFile(
                header["file"], header["size"], stream, header.get("sha256")
            )

    @staticmethod
    def _result(stream, operation, progress):
        for _ in range(32):
            reply = _read(stream, MAX_REPLY)
            if set(reply) == {"progress"} and progress is not None:
                phase, world = reply["progress"]
                progress(phase, world)
                continue
            if set(reply) == {"error"}:
                raise ValueError(reply["error"])
            if set(reply) != {"result"} or not isinstance(reply["result"], dict):
                break
            result = reply["result"]
            if operation == "export_report":
                try:
                    return result["filename"], base64.b64decode(
                        result["data"], validate=True
                    )
                except KeyError, binascii.Error:
                    break
            return result
        raise ValueError("Ответ владельца не подтверждён.")

    def reset(self, server, dimension, confirmation, progress):
        """Forward a reset and stream owner service phases back to the menu."""
        return self._request(
            "reset", server, dimension, confirmation, _progress=progress
        )

    def __getattr__(self, operation):
        if operation not in OPERATIONS:
            raise AttributeError(operation)
        return partial(self._request, operation)

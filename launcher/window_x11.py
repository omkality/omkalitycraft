"""EWMH requests for windows that advertise the launched process ID on X11."""

import ctypes as c
import struct
from collections.abc import Callable, Generator
from contextlib import contextmanager


class _Screens(c.Structure):
    _fields_ = [("root", c.POINTER(c.c_uint32)), ("count", c.c_int), ("index", c.c_int)]


class _Cookie(c.Structure):
    _fields_ = [("sequence", c.c_uint)]


class _Reply(c.Structure):
    # Both xcb_intern_atom_reply_t and xcb_get_property_reply_t start with this
    # header. The latter places its payload immediately after the 32-byte reply.
    _fields_ = [
        ("type", c.c_uint8),
        ("format", c.c_uint8),
        ("sequence", c.c_uint16),
        ("length", c.c_uint32),
        ("atom", c.c_uint32),
    ]


def _library() -> c.CDLL:
    lib = c.CDLL("libxcb.so.1")
    lib.xcb_connect.restype = lib.xcb_get_setup.restype = c.c_void_p
    lib.xcb_setup_roots_iterator.restype = _Screens
    lib.xcb_send_event_checked.restype = _Cookie
    lib.xcb_request_check.restype = c.c_void_p
    lib.xcb_intern_atom.restype = lib.xcb_get_property.restype = _Cookie
    lib.xcb_intern_atom_reply.restype = lib.xcb_get_property_reply.restype = c.POINTER(
        _Reply
    )
    return lib


@contextmanager
def window_manager() -> Generator[Callable[[int, set[int]], None]]:
    """Use a short-lived connection, independent of Qt and its GUI thread."""
    lib = _library()
    screen = c.c_int()
    connection = c.c_void_p(lib.xcb_connect(None, c.byref(screen)))
    if not connection:
        raise OSError("No X11 display")
    try:
        if lib.xcb_connection_has_error(connection):
            raise OSError("Cannot connect to X11")
        setup = c.c_void_p(lib.xcb_get_setup(connection))
        screens = lib.xcb_setup_roots_iterator(setup)
        if not 0 <= screen.value < screens.count:
            raise OSError("Unknown X11 screen")
        for _ in range(screen.value):
            lib.xcb_screen_next(c.byref(screens))
        root = screens.root[0]

        yield _requests(lib, connection, root)
    finally:
        lib.xcb_disconnect(connection)


def _requests(lib: c.CDLL, connection: c.c_void_p, root: int):
    free = c.CDLL(None).free
    free.restype = None

    def atom(name: bytes) -> int:
        request = lib.xcb_intern_atom(connection, 0, len(name), name)
        reply = lib.xcb_intern_atom_reply(connection, request, None)
        if not reply:
            raise OSError("X11 server unavailable")
        try:
            return reply.contents.atom
        finally:
            free(reply)

    def values(window: int, prop: int, kind: int) -> tuple[int, ...]:
        request = lib.xcb_get_property(connection, 0, window, prop, kind, 0, 4096)
        reply = lib.xcb_get_property_reply(connection, request, None)
        if not reply:
            return ()  # A window can disappear during the query.
        try:
            header = reply.contents
            if header.format != 32 or header.atom != kind or header.length > 4096:
                return ()
            data = c.string_at(c.addressof(header) + 32, header.length * 4)
            return struct.unpack(f"={header.length}I", data)
        finally:
            free(reply)

    clients = atom(b"_NET_CLIENT_LIST")
    owner = atom(b"_NET_WM_PID")
    window_type = atom(b"_NET_WM_WINDOW_TYPE")
    normal = atom(b"_NET_WM_WINDOW_TYPE_NORMAL")
    state = atom(b"_NET_WM_STATE")
    vertical = atom(b"_NET_WM_STATE_MAXIMIZED_VERT")
    horizontal = atom(b"_NET_WM_STATE_MAXIMIZED_HORZ")
    excluded = {atom(b"_NET_WM_STATE_FULLSCREEN"), atom(b"_NET_WM_STATE_HIDDEN")}

    def maximize(pid: int, seen: set[int]) -> None:
        # Protocol atom IDs: WINDOW 33, CARDINAL 6, ATOM 4, WM_TRANSIENT_FOR 68.
        for window in values(root, clients, 33):
            if window in seen or values(window, owner, 6) != (pid,):
                continue
            kinds = values(window, window_type, 4)
            if (kinds and kinds[0] != normal) or values(window, 68, 33):
                continue
            seen.add(window)
            if excluded.isdisjoint(values(window, state, 4)):
                # ClientMessage, format 32, _NET_WM_STATE_ADD, source application.
                event = struct.pack(
                    "=BBHII5I", 33, 32, 0, window, state, 1, vertical, horizontal, 1, 0
                )
                # Wait for the X server to accept the event before disconnecting.
                request = lib.xcb_send_event_checked(
                    connection, 0, root, (1 << 19) | (1 << 20), event
                )
                error = lib.xcb_request_check(connection, request)
                if error:
                    free(c.c_void_p(error))

    return maximize

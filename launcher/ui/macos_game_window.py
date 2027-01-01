"""Locate only the frontmost game's frame in Cocoa points, without reading screen pixels."""

import ctypes as c
import sys
from collections.abc import Callable
from functools import cache

from PySide6.QtCore import QRect


@cache
def _window_query() -> Callable[[int], QRect | None]:
    cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    objc = c.CDLL("/usr/lib/libobjc.A.dylib")
    ptr = c.c_void_p
    rect = c.c_double * 4
    get_class = c.CFUNCTYPE(ptr, c.c_char_p)(("objc_getClass", objc))
    selector = c.CFUNCTYPE(ptr, c.c_char_p)(("sel_registerName", objc))
    send = c.CFUNCTYPE(ptr, ptr, ptr)(("objc_msgSend", objc))
    process_id = c.CFUNCTYPE(c.c_int, ptr, ptr)(("objc_msgSend", objc))
    workspace = send(get_class(b"NSWorkspace"), selector(b"sharedWorkspace"))
    frontmost = selector(b"frontmostApplication")
    pid = selector(b"processIdentifier")

    windows = c.CFUNCTYPE(ptr, c.c_uint32, c.c_uint32)(
        ("CGWindowListCopyWindowInfo", cg)
    )
    bounds = c.CFUNCTYPE(c.c_bool, ptr, c.POINTER(rect))(
        ("CGRectMakeWithDictionaryRepresentation", cg)
    )
    count = c.CFUNCTYPE(c.c_long, ptr)(("CFArrayGetCount", cf))
    item = c.CFUNCTYPE(ptr, ptr, c.c_long)(("CFArrayGetValueAtIndex", cf))
    value = c.CFUNCTYPE(ptr, ptr, ptr)(("CFDictionaryGetValue", cf))
    number = c.CFUNCTYPE(c.c_bool, ptr, c.c_int, c.POINTER(c.c_int32))(
        ("CFNumberGetValue", cf)
    )
    release = c.CFUNCTYPE(None, ptr)(("CFRelease", cf))
    owner_key = ptr.in_dll(cg, "kCGWindowOwnerPID")
    layer_key = ptr.in_dll(cg, "kCGWindowLayer")
    frame_key = ptr.in_dll(cg, "kCGWindowBounds")

    def integer(entry, key):
        result = c.c_int32()
        field = value(entry, key)
        if field and number(field, 3, c.byref(result)):  # kCFNumberSInt32Type
            return result.value
        return None

    def query(target: int) -> QRect | None:
        if process_id(send(workspace, frontmost), pid) != target:
            return None
        # On-screen windows, front to back, excluding desktop elements.
        entries = windows(1 | 16, 0)
        if not entries:
            return None
        try:
            for index in range(count(entries)):
                entry = item(entries, index)
                if (
                    integer(entry, owner_key) != target
                    or integer(entry, layer_key) != 0
                ):
                    continue
                frame = rect()
                data = value(entry, frame_key)
                if data and bounds(data, c.byref(frame)):
                    return QRect(*(round(v) for v in frame))
        finally:
            release(entries)
        return None

    return query


def front_game_rect(pid: int) -> QRect | None:
    """Return no frame while another application is active or the game is minimized."""
    if sys.platform == "darwin" and pid > 0:
        try:
            return _window_query()(pid)
        except OSError, AttributeError, ValueError, OverflowError:
            pass
    return None

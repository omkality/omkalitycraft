"""Locate only the frontmost game's frame in Cocoa points, without reading screen pixels."""

import ctypes as c
import sys
from collections.abc import Callable
from functools import cache
from typing import NamedTuple

from PySide6.QtCore import QRect


class GameFrame(NamedTuple):
    """Client area in points and whether the JVM owns the exclusive display."""

    content: QRect
    exclusive: bool = False


@cache
def _window_query() -> Callable[[int], GameFrame | None]:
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
    shielding = c.CFUNCTYPE(c.c_int32)(("CGShieldingWindowLevel", cg))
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

    def query(target: int) -> GameFrame | None:
        if process_id(send(workspace, frontmost), pid) != target:
            return None
        # On-screen windows, front to back, excluding desktop elements.
        entries = windows(1 | 16, 0)
        if not entries:
            return None
        try:
            for index in range(count(entries)):
                entry = item(entries, index)
                if integer(entry, owner_key) != target:
                    continue
                layer = integer(entry, layer_key)
                if layer not in (0, shielding()):
                    continue
                frame = rect()
                data = value(entry, frame_key)
                if data and bounds(data, c.byref(frame)):
                    box = QRect(*(round(v) for v in frame))
                    # The normal LWJGL 2 window includes a standard Cocoa title bar.
                    if layer == 0:
                        return GameFrame(box.adjusted(0, 28, 0, 0))
                    return GameFrame(box, True)
        finally:
            release(entries)
        return None

    return query


def front_game_frame(pid: int) -> GameFrame | None:
    """Return no frame while another application is active or the game is minimized."""
    if sys.platform == "darwin" and pid > 0:
        try:
            return _window_query()(pid)
        except OSError, AttributeError, ValueError, OverflowError:
            pass
    return None


def follow_exclusive_display(view: int, exclusive: bool) -> None:
    """Match LWJGL's display level only while its full-screen window is frontmost."""
    if sys.platform != "darwin" or not view:
        return
    try:
        cg = c.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        objc = c.CDLL("/usr/lib/libobjc.A.dylib")
        ptr = c.c_void_p
        selector = c.CFUNCTYPE(ptr, c.c_char_p)(("sel_registerName", objc))
        send = c.CFUNCTYPE(ptr, ptr, ptr)(("objc_msgSend", objc))
        set_level = c.CFUNCTYPE(None, ptr, ptr, c.c_long)(("objc_msgSend", objc))
        shield = c.CFUNCTYPE(c.c_int32)(("CGShieldingWindowLevel", cg))
        window = send(view, selector(b"window"))
        if window:
            set_level(window, selector(b"setLevel:"), shield() + 1 if exclusive else 3)
    except OSError, AttributeError:
        return

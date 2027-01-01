"""Keep the launcher out of the Mac Dock while it supervises the game."""

import contextlib
import ctypes
import sys
from collections.abc import Callable
from functools import cache

from PySide6.QtGui import QGuiApplication


@cache
def _activation_policy() -> Callable[[int], None]:
    """Bind the Cocoa selectors once for the lifetime of the Qt application."""
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    pointer = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = pointer
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = pointer
    application = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", objc))
    current = ctypes.CFUNCTYPE(ctypes.c_long, pointer, pointer)(("objc_msgSend", objc))
    change = ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer, ctypes.c_long)(
        ("objc_msgSend", objc)
    )
    app = application(
        objc.objc_getClass(b"NSApplication"),
        objc.sel_registerName(b"sharedApplication"),
    )
    get_policy = objc.sel_registerName(b"activationPolicy")
    set_policy = objc.sel_registerName(b"setActivationPolicy:")

    def ensure(target: int) -> None:
        if app and current(app, get_policy) != target:
            change(app, set_policy, target)

    return ensure


def set_launcher_dock_visible(visible: bool) -> None:
    """Switch the running Cocoa app between regular and accessory modes."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return
    with contextlib.suppress(OSError, AttributeError):
        _activation_policy()(0 if visible else 1)

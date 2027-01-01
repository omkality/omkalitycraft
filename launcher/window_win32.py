"""One-shot maximize requests to resizable top-level game windows on Windows."""

import ctypes
from ctypes import wintypes
from functools import cache

_GWL_STYLE = -16
_GW_OWNER = 4
_WINDOW_STYLE = 0x00C00000 | 0x00010000  # WS_CAPTION | WS_MAXIMIZEBOX
_SW_MAXIMIZE = 3


@cache
def _user32():
    api = ctypes.WinDLL("user32")
    hwnd = wintypes.HWND
    visitor = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd, wintypes.LPARAM)
    api.EnumWindows.argtypes = [visitor, wintypes.LPARAM]
    api.GetWindowThreadProcessId.argtypes = [hwnd, ctypes.POINTER(wintypes.DWORD)]
    api.GetWindowLongW.argtypes = [hwnd, ctypes.c_int]
    api.GetWindow.argtypes = [hwnd, wintypes.UINT]
    api.GetWindow.restype = hwnd
    api.IsWindowVisible.argtypes = api.IsIconic.argtypes = api.IsZoomed.argtypes = [
        hwnd
    ]
    api.ShowWindowAsync.argtypes = [hwnd, ctypes.c_int]

    return api, visitor


def maximize(pid: int, seen: set[int]) -> None:
    """Ask the owning UI thread to maximize each new, visible game window once."""
    api, visitor = _user32()

    @visitor
    def visit(window: int, _: int) -> bool:
        owner = wintypes.DWORD()
        api.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value != pid or window in seen:
            return True
        style = api.GetWindowLongW(window, _GWL_STYLE)
        if (
            style & _WINDOW_STYLE != _WINDOW_STYLE
            or not api.IsWindowVisible(window)
            or api.GetWindow(window, _GW_OWNER)
        ):
            return True
        if (
            api.IsIconic(window)
            or api.IsZoomed(window)
            or api.ShowWindowAsync(window, _SW_MAXIMIZE)
        ):
            seen.add(window)
        return True

    api.EnumWindows(visit, 0)

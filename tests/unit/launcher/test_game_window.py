from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from launcher import game_window, window_win32


@pytest.mark.parametrize(
    ("backend", "scale", "expected"),
    [
        ("cocoa", 2, ["--width", "1512", "--height", "834"]),
        ("windows", 1.5, ["--width", "2268", "--height", "1251"]),
        ("xcb", 1, ["--width", "1512", "--height", "834"]),
        ("wayland", 2, ["--width", "1512", "--height", "834"]),
        ("offscreen", 1, []),
        ("xcb", float("nan"), []),
    ],
)
def test_window_dimensions_are_read_on_ui_thread_only(
    monkeypatch, backend, scale, expected
):
    monkeypatch.setattr(game_window._screen, "size", (800, 600))
    app = Mock()
    app.platformName.return_value = backend
    app.style.return_value.pixelMetric.return_value = 28
    screen = app.primaryScreen.return_value
    screen.devicePixelRatio.return_value = scale
    work = screen.availableGeometry.return_value
    work.width.return_value = 1512
    work.height.return_value = 862
    game_window.observe_screen(app)
    app.reset_mock()
    with ThreadPoolExecutor(max_workers=1) as pool:
        for pack in ("dj2", "cte2", "pumpkin", "horizon"):
            release = SimpleNamespace(pack_id=pack)
            assert (
                pool.submit(game_window.window_arguments, release).result() == expected
            )
        assert game_window.window_arguments(SimpleNamespace(pack_id="other")) == []
    assert app.mock_calls == []


@pytest.mark.parametrize(
    "screen", [None, RuntimeError("screen removed"), (0, 0), (800, 18)]
)
def test_missing_work_area_does_not_reuse_previous_monitor(monkeypatch, screen):
    monkeypatch.setattr(game_window._screen, "size", (800, 600))
    app = Mock()
    app.platformName.return_value = "cocoa"
    app.style.return_value.pixelMetric.return_value = 28
    if isinstance(screen, RuntimeError):
        app.primaryScreen.side_effect = screen
    elif screen is None:
        app.primaryScreen.return_value = None
    else:
        area = app.primaryScreen.return_value.availableGeometry.return_value
        area.width.return_value, area.height.return_value = screen
    game_window.observe_screen(app)
    assert game_window.window_arguments(SimpleNamespace(pack_id="dj2")) == []


def test_native_requests_are_scoped_to_new_resizable_process_windows(monkeypatch):
    process = Mock(pid=42)
    process.poll.return_value = None
    monkeypatch.setattr(game_window.time, "sleep", lambda _: None)
    api = Mock()
    rounds = iter([range(1, 8), range(1, 9)])

    def enumerate_windows(callback, data):
        for handle in next(rounds):
            assert callback(handle, data)

    def identify(handle, target):
        target._obj.value = 99 if handle == 1 else 42

    api.EnumWindows.side_effect = enumerate_windows
    api.GetWindowThreadProcessId.side_effect = identify
    api.GetWindowLongW.side_effect = lambda handle, _: 0 if handle == 2 else 0xCF0000
    api.GetWindow.side_effect = lambda handle, _: handle == 3
    api.IsWindowVisible.side_effect = lambda handle: handle != 4
    api.IsIconic.side_effect = lambda handle: handle == 5
    api.IsZoomed.side_effect = lambda handle: handle == 6
    monkeypatch.setattr(window_win32, "_user32", lambda: (api, lambda f: f))
    seen = set()
    window_win32.maximize(process.pid, seen)
    window_win32.maximize(process.pid, seen)
    assert api.ShowWindowAsync.call_args_list == [call(7, 3), call(8, 3)]


def test_launch_window_can_be_replaced_without_controlling_later_resizes(monkeypatch):
    process = Mock(pid=42)
    process.poll.return_value = None
    monkeypatch.setattr(game_window.time, "sleep", lambda _: None)
    windows = iter([set(), {12}, {12}, {14}])
    requests = []

    def maximize(pid, seen):
        assert pid == process.pid
        for handle in next(windows) - seen:
            seen.add(handle)
            requests.append(handle)

    game_window._watch(process, maximize, 2)
    assert requests == [12, 14]
    process.poll.return_value = 1
    game_window._watch(process, maximize, 2)


def test_native_window_search_times_out(monkeypatch):
    process = Mock(pid=42)
    process.poll.return_value = None
    monkeypatch.setattr(game_window.time, "monotonic", Mock(side_effect=[0, 0, 61]))
    monkeypatch.setattr(game_window.time, "sleep", lambda _: None)
    request = Mock()
    game_window._watch(process, request, 1)
    request.assert_called_once_with(42, set())

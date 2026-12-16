from launcher.install import Progress
from launcher.ui.startup import StartupWindow


def test_update_window_shows_remaining_size_and_clears_download_on_unpack(qtbot):
    win = StartupWindow()
    qtbot.addWidget(win)
    win.show()
    assert not win.bar.isVisible()
    win.set_status(
        Progress(
            "Обновляем лаунчер", 27 * 1024**2, 50 * 1024**2, bytes_per_second=137 * 1024
        )
    )
    qtbot.waitUntil(
        lambda: (
            win.bar.isVisible() and win.amount.width() >= win.amount.sizeHint().width()
        )
    )
    assert win.percent.text() == "54%" and win.bar.value() == 54
    assert win.amount.text() == "27.0 из 50.0 МБ"
    assert win.remaining.text() == "Осталось 23.0 МБ"
    assert win.speed.text() == "137 КБ/с"
    for label in (win.title, win.percent, win.amount, win.remaining, win.speed):
        assert win.rect().contains(label.geometry())
        assert label.width() >= label.fontMetrics().horizontalAdvance(label.text())
    win.set_status(Progress("Обновляем лаунчер", 50 * 1024**2 - 1, 50 * 1024**2))
    assert win.remaining.text() == "Осталось < 0.1 МБ"
    assert win.bar.value() == 99 and not win.speed.text()
    win.set_status(Progress("Обновляем лаунчер", 50 * 1024**2, 50 * 1024**2))
    assert win.bar.value() == 100 and win.remaining.text() == "Осталось 0.0 МБ"
    win.set_status(Progress("Распаковываем обновление лаунчера…", 0, 0))
    assert win.title.text().startswith("Распаковываем")
    assert all(
        not w.isVisible()
        for w in (win.bar, win.percent, win.amount, win.remaining, win.speed)
    )

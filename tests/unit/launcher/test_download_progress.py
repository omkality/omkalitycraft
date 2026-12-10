from launcher.download_progress import DownloadRate, format_download_speed


def test_download_rate_uses_recent_network_bytes(monkeypatch):
    now = 100.0
    monkeypatch.setattr("launcher.download_progress.monotonic", lambda: now)
    rate = DownloadRate()
    now += 1
    assert rate.sample() is None

    rate.record(2 * 1024**2)
    now += 1
    assert format_download_speed(rate.sample()) == "1.0 МБ/с"

    now += 3
    rate.record(768 * 1024)
    assert format_download_speed(rate.sample()) == "256 КБ/с"

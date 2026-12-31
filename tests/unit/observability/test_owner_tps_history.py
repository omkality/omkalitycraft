import json
import os
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from omk.cli import main
from omk.labs.recovery.recovery_console import ConsoleConfig
from omk.owner.admin import _write_private
from omk.owner.panels import (
    console_tps_samples as samples,
    owner_tps_history as history,
)
from tests.fixtures.unit.observability.owner_metrics import endpoint
from tests.fixtures.unit.owner.operator_commands import config

CONSOLES = {
    "cte2": ConsoleConfig(25575, "unused", adapter="forge120-rcon-v1"),
    "horizon": ConsoleConfig(25576, adapter="horizon-http-v1"),
    "pumpkin": ConsoleConfig(25577, "unused", adapter="pumpkin-msmp-v1"),
}


def series(values, **labels):
    return {"metric": {"host": "test", "service": "dj2", **labels}, "values": values}


def test_zero_remains_a_measurement_and_absent_or_nan_points_remain_gaps():
    points = history.project(
        [series([[700, "0"], [710, "NaN"], [715, "20"]])],
        {"host": "test"},
        "dj2",
        700,
        1000,
    )
    assert len(points) == 61
    assert [p.tps for p in points[:4]] == [0.0, None, None, 20.0]


@pytest.mark.parametrize("server", CONSOLES)
def test_console_publishes_only_latest_numeric_point(tmp_path, monkeypatch, server):
    settings, _ = config(tmp_path)
    settings = replace(settings, servers={server: tmp_path}, game_consoles=CONSOLES)
    output = tmp_path / "points"
    output.mkdir(mode=0o755)
    monkeypatch.setattr(
        samples, "game_credential", lambda *_: (CONSOLES[server], "private")
    )
    clock = 950
    tps = 20.0
    monkeypatch.setattr(samples.time, "time", lambda: clock)
    if server == "cte2":
        monkeypatch.setattr(
            samples,
            "command",
            lambda *_, **kw: f"Overall: Mean tick time: 1.0 ms. Mean TPS: {tps}",
        )
    elif server == "horizon":
        monkeypatch.setattr(
            samples.horizon_console,
            "_game",
            lambda *_: {"mspt": {"average": 1.0}, "tps": tps},
        )
    else:
        monkeypatch.setattr(samples, "pumpkin_ticks", lambda _: (1.0, tps))

    path = output / f"{server}.lp"
    for clock, tps in [(950, 20.0), (1002, 0.0)]:
        samples.sample(settings, server, output=output)
        assert list(output.iterdir()) == [path]
        assert path.read_bytes() == (
            f"omk_console,service={server} tps={tps},sampled_seconds={clock}\n".encode()
        )
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o644
    assert not (settings.private / "console-tps").exists()


@pytest.mark.parametrize("tps", [-1, 21, True, float("inf"), float("nan")])
def test_bad_sample_cannot_refresh_an_old_point(tmp_path, monkeypatch, tps):
    settings, _ = config(tmp_path)
    settings = replace(settings, servers={"pumpkin": tmp_path}, game_consoles=CONSOLES)
    monkeypatch.setattr(
        samples, "game_credential", lambda *_: (CONSOLES["pumpkin"], "private")
    )
    monkeypatch.setattr(samples, "pumpkin_ticks", lambda _: (1.0, tps))
    point = tmp_path / "pumpkin.lp"
    point.write_bytes(b"old")
    with pytest.raises(ValueError):
        samples.sample(settings, "pumpkin", output=tmp_path)
    assert point.read_bytes() == b"old"


@pytest.mark.parametrize(
    "server", ["dj2", "../cte2", "cte2,tag=x", "unknown", "horizon"]
)
def test_console_rejects_unmanaged_id_or_mismatched_adapter_before_sampling(
    tmp_path, server
):
    settings, _ = config(tmp_path)
    settings = replace(settings, game_consoles={server: CONSOLES["cte2"]})
    with pytest.raises(ValueError, match="Unsupported TPS source"):
        samples.sample(settings, server, output=tmp_path)


@pytest.mark.skipif(
    os.name == "nt", reason="systemd output links are a POSIX deployment concern"
)
def test_tps_output_rejects_linked_files_and_directories(tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"old")
    link = tmp_path / "cte2.lp"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        samples._publish(link, "cte2", 7.5)
    assert link.is_symlink() and target.read_bytes() == b"old"
    folder = tmp_path / "linked"
    folder.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        samples._publish(folder / "pumpkin.lp", "pumpkin", 7.5)
    assert not (tmp_path / "pumpkin.lp").exists()


def test_failed_publish_preserves_previous_point_and_cleans_up(tmp_path, monkeypatch):
    point = tmp_path / "cte2.lp"
    point.write_bytes(b"old")

    def refuse_replace(source, dest):
        assert source.parent == tmp_path and dest == point
        assert point.read_bytes() == b"old"
        assert source.read_bytes().startswith(b"omk_console,service=cte2 tps=12.5,")
        raise OSError("replacement rejected")

    monkeypatch.setattr(Path, "replace", refuse_replace)
    with pytest.raises(OSError, match="replacement rejected"):
        samples._publish(point, "cte2", 12.5)
    assert list(tmp_path.iterdir()) == [point]
    assert point.read_bytes() == b"old"


def test_legacy_history_is_ignored_when_prometheus_is_disabled(tmp_path, monkeypatch):
    settings, path = config(tmp_path)
    settings = replace(settings, servers={"cte2": tmp_path}, game_consoles=CONSOLES)
    monkeypatch.setattr(history, "load_operator_config", lambda _: settings)
    monkeypatch.setattr(history.time, "time", lambda: 1000)
    legacy = settings.private / "console-tps/cte2.json"
    _write_private(legacy, settings.private, {"samples": [[1000, 20.0]]})
    before = legacy.read_bytes()
    result = history.TpsHistory.model_validate(history.run(path, "cte2"))
    assert result.ok and result.state == "disabled"
    assert all(point.tps is None for point in result.points)
    assert legacy.read_bytes() == before


@pytest.mark.parametrize(
    "rows",
    [
        [series([[701, "20"]])],
        [series([[1005, "20"]])],
        [series([[700, "20"], [700, "19"]])],
        [series([[705, "20"], [700, "19"]])],
        [series([[700, "20"]], service="other")],
        [series([[700, "20"]]), series([[700, "19"]])],
        [series([[700 + i * 5, "20"] for i in range(62)])],
    ],
    ids=[
        "off-grid",
        "future",
        "duplicate",
        "unordered",
        "wrong-server",
        "ambiguous",
        "too-many",
    ],
)
def test_ambiguous_or_malformed_history_never_draws_a_guessed_curve(rows):
    with pytest.raises(ValueError):
        history.project(rows, {"host": "test"}, "dj2", 700, 1000)


@pytest.mark.parametrize("server", ["dj2", *CONSOLES])
def test_real_range_http_is_bounded_bound_and_preserves_outage(
    tmp_path, monkeypatch, server
):
    settings, path = config(tmp_path)
    settings = replace(settings, servers={server: tmp_path}, game_consoles=CONSOLES)
    monkeypatch.setattr(history, "load_operator_config", lambda _: settings)
    monkeypatch.setattr(history.time, "time", lambda: 1002)
    payload = json.dumps(
        {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    series([[700, "20"], [705, "0"], [720, "19"]], service=server)
                ],
            },
        }
    ).encode()
    with endpoint(payload) as (origin, requests):
        _write_private(
            settings.private / "tui.json",
            settings.private,
            {"schema": 1, "host": "test", "prometheus_origin": origin},
        )
        result = history.run(path, server)
        assert len(requests) == 1
        assert history.run(path, "unknown")["error"] == "invalid_configuration"
        assert len(requests) == 1
    value = history.TpsHistory.model_validate(result)
    assert value.ok and value.state == "partial"
    assert value.points[1].tps == 0 and value.points[2].tps is None
    request = urlsplit(requests[0])
    query = parse_qs(request.query)
    assert request.path == "/api/v1/query_range" and query["step"] == ["5"]
    assert query["start"] == ["700"] and query["end"] == ["1000"]
    assert f'omk_game_tps{{host="test",service="{server}"}}' in query["query"][0]
    assert "(up == 1)" in query["query"][0]


@pytest.mark.parametrize(
    "payload",
    [
        b"bad",
        b"x" * 65537,
        b'{"status":"success","data":{"resultType":"vector","result":[]}}',
    ],
    ids=["bad-json", "size-limit", "wrong-result-type"],
)
def test_query_failure_is_not_a_zero_tps_history(tmp_path, payload):
    settings, path = config(tmp_path)
    with endpoint(payload) as (origin, _):
        _write_private(
            settings.private / "tui.json",
            settings.private,
            {"schema": 1, "host": "test", "prometheus_origin": origin},
        )
        value = history.run(path, "dj2")
    assert not value["ok"] and value["state"] == "unavailable" and not value["points"]
    assert value["error"] == "history_unavailable"


def test_empty_matrix_is_an_explicit_missing_history(tmp_path):
    settings, path = config(tmp_path)
    payload = b'{"status":"success","data":{"resultType":"matrix","result":[]}}'
    with endpoint(payload) as (origin, _):
        _write_private(
            settings.private / "tui.json",
            settings.private,
            {"schema": 1, "host": "test", "prometheus_origin": origin},
        )
        value = history.run(path, "dj2")
    assert value["ok"] and value["state"] == "missing"
    assert len(value["points"]) == 61 and all(p["tps"] is None for p in value["points"])


@pytest.mark.parametrize("window", ["5m", "15m", "1h", "3h"])
def test_all_periods_are_bounded_and_long_periods_preserve_interval_minima(
    tmp_path, monkeypatch, window
):
    settings, path = config(tmp_path)
    monkeypatch.setattr(history.time, "time", lambda: 12002)
    duration, step = history.WINDOWS[window]
    start, end = 12000 - duration, 12000
    payload = json.dumps(
        {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [series([[start, "20"], [start + step, "7"], [end, "19"]])],
            },
        }
    ).encode()
    with endpoint(payload) as (origin, requests):
        _write_private(
            settings.private / "tui.json",
            settings.private,
            {"schema": 1, "host": "test", "prometheus_origin": origin},
        )
        value = history.run(path, "dj2", window)
    assert value["ok"] and value["state"] == "partial"
    assert len(value["points"]) == 61 and value["step"] == step
    assert value["end"] == end and value["end"] - value["start"] == duration
    assert value["points"][1]["tps"] == 7 and value["points"][2]["tps"] is None
    params = parse_qs(urlsplit(requests[0]).query)
    assert params["step"] == [str(step)]
    if step > 5:
        assert (
            "min_over_time(" in params["query"][0]
            and f"[{step}s]" in params["query"][0]
        )
    else:
        assert "min_over_time(" not in params["query"][0]


def test_cli_is_read_only_and_keeps_older_result_contract(tmp_path, capsys):
    _, path = config(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    prefix = ["admin", "--config", str(path)]
    assert main([*prefix, "tps-history", "--server", "dj2"]) == 0
    assert (
        history.TpsHistory.model_validate_json(capsys.readouterr().out).state
        == "disabled"
    )
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert main([*prefix, "tps-history", "--server", "other"]) == 1
    assert (
        history.TpsHistory.model_validate_json(capsys.readouterr().out).error
        == "invalid_configuration"
    )
    assert (
        main([*prefix, "--result-version", "1", "tps-history", "--server", "dj2"]) == 1
    )
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "unsupported_action"


def test_published_history_schema_matches_model():
    path = Path(__file__).parents[3] / "docs/contracts/owner-tps-history-v1.schema.json"
    assert json.loads(path.read_bytes()) == history.TpsHistory.model_json_schema()

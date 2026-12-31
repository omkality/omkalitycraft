import copy
import json
import tomllib

import pytest

from omk.observability.monitoring_config import render
from tests.fixtures.unit.observability.monitoring_config import config

__all__ = ["config"]


def test_console_tps_changes_only_the_agent_and_rules(config):
    env = {"OMK_METRICS_INTERVAL_SECONDS": "5"}
    original = render(config, env)
    console = render(config, {**env, "OMK_METRICS_CONSOLE_TPS": "1"})
    assert {k for k in original if console[k] != original[k]} == {
        "telegraf.conf",
        "rules.json",
    }
    inputs = tomllib.loads(console["telegraf.conf"])["inputs"]
    assert inputs["file"] == [
        {"files": ["/run/omk-console-tps/*.lp"], "data_format": "influx"}
    ]
    assert "file" not in tomllib.loads(original["telegraf.conf"])["inputs"]
    assert "omk_console" not in original["rules.json"]


def test_console_tps_rejects_an_interval_too_slow_for_fresh_samples(config):
    with pytest.raises(ValueError, match="five-second"):
        render(
            config,
            {"OMK_METRICS_CONSOLE_TPS": "1", "OMK_METRICS_INTERVAL_SECONDS": "30"},
        )


def test_standard_tools_receive_valid_data_and_actual_dimension_mapping(config):
    files = render(config, {})
    prometheus = json.loads(files["prometheus.json"])
    agent = tomllib.loads(files["telegraf.conf"])
    rules = json.loads(files["rules.json"])
    assert prometheus["storage"]["tsdb"]["retention"] == {
        "time": "180d",
        "size": "1024MB",
    }
    assert prometheus["scrape_configs"][1]["metric_relabel_configs"][-1] == {
        "source_labels": ["__name__", "id"],
        "regex": "mc_dimension_.*;-11",
        "target_label": "dimension",
        "replacement": "2",
    }
    assert prometheus["scrape_configs"][1]["metric_relabel_configs"][0] == {
        "source_labels": ["__name__"],
        "regex": "mc_dimension_chunks_loaded",
        "action": "drop",
    }
    assert (
        prometheus["scrape_configs"][1]["metric_relabel_configs"][1]["target_label"]
        == "dimension_type"
    )
    assert agent["inputs"]["cgroup"][1]["paths"] == ["/cgroups/omk-dj2"]
    assert "memory.events" in agent["inputs"]["cgroup"][1]["files"]
    assert agent["outputs"]["prometheus_client"][0]["expiration_interval"] == "90s"
    assert {r["record"] for r in rules["groups"][0]["rules"]} == {
        "omk_game_online",
        "omk_game_tps",
        "omk_game_tick_mean_ms",
        "omk_game_progress_observed",
    }
    assert "I:listen_port=19565" in files["dj2.exporter.cfg"]


def test_overrides_are_rendered_without_mutating_profile(config):
    before = copy.deepcopy(config)
    files = render(
        config,
        {
            "OMK_METRICS_INTERVAL_SECONDS": "5",
            "OMK_METRICS_RETENTION_DAYS": "7",
            "OMK_METRICS_RETENTION_MIB": "256",
        },
    )
    assert config == before
    assert json.loads(files["prometheus.json"])["global"]["scrape_interval"] == "5s"
    assert "15s" in files["rules.json"]
    assert tomllib.loads(files["telegraf.conf"])["agent"]["interval"] == "5s"


def test_non_game_service_gets_cgroup_metrics_without_fabricated_game_online(config):
    config["services"]["auth"] = {
        "cgroup": "omkauth.slice",
        "release": "configured-auth-release",
        "target": None,
        "dimension_aliases": {},
    }
    files = render(config, {})
    jobs = json.loads(files["prometheus.json"])["scrape_configs"]
    assert [job["job_name"] for job in jobs] == ["host", "dj2"]
    assert "auth.exporter.cfg" not in files
    agent = tomllib.loads(files["telegraf.conf"])
    assert agent["inputs"]["cgroup"][-1]["tags"]["service"] == "auth"


def test_legacy_collector_profile_is_not_silently_reinterpreted(config):
    config["schema"] = 1
    with pytest.raises(ValueError, match="Invalid monitoring configuration"):
        render(config, {})


@pytest.mark.parametrize("bad", ["../escape", "/root", "x/*", "x/../secret", "x\n"])
def test_cgroup_cannot_escape_or_expand_into_other_services(config, bad):
    config["services"]["dj2"]["cgroup"] = bad
    with pytest.raises(ValueError):
        render(config, {})


@pytest.mark.parametrize(
    "bad", ["user:pass@host:123", "host:0", "host:65536", "http://x:1"]
)
def test_targets_are_plain_explicit_endpoints(config, bad):
    config["services"]["dj2"]["target"] = bad
    with pytest.raises(ValueError):
        render(config, {})


@pytest.mark.parametrize(
    "source,target", [("-0", "2"), ("2", "2147483648"), ("x", "1")]
)
def test_bad_dimension_mapping_rejected(config, source, target):
    config["services"]["dj2"]["dimension_aliases"] = {source: target}
    with pytest.raises(ValueError):
        render(config, {})


@pytest.mark.parametrize("bad", ["0", "301", "no", "30\n", "999999999999"])
def test_interval_validation_does_not_echo_value(config, bad):
    with pytest.raises(
        ValueError, match="Invalid monitoring setting: INTERVAL_SECONDS"
    ):
        render(config, {"OMK_METRICS_INTERVAL_SECONDS": bad})


def test_scrape_limits_reach_every_game_job_without_changing_other_files(config):
    config["services"]["second"] = {
        **copy.deepcopy(config["services"]["dj2"]),
        "cgroup": "omk-second",
        "target": "second:19565",
    }
    before = copy.deepcopy(config)
    defaults = render(config, {})
    files = render(
        config,
        {
            "OMK_METRICS_SCRAPE_SAMPLE_LIMIT": "1200",
            "OMK_METRICS_SCRAPE_BODY_MIB": "1",
        },
    )
    assert config == before
    original = json.loads(defaults["prometheus.json"])
    changed = json.loads(files["prometheus.json"])
    assert changed["scrape_configs"][0] == original["scrape_configs"][0]
    for job, old in zip(
        changed["scrape_configs"][1:], original["scrape_configs"][1:], strict=True
    ):
        assert job.pop("sample_limit") == 1200
        assert job.pop("body_size_limit") == "1MB"
        old.pop("sample_limit")
        old.pop("body_size_limit")
        assert job == old
    for name in files.keys() - {"prometheus.json"}:
        assert files[name] == defaults[name]


def test_explicit_default_scrape_limits_preserve_every_rendered_byte(config):
    assert render(
        config,
        {
            "OMK_METRICS_SCRAPE_SAMPLE_LIMIT": "20000",
            "OMK_METRICS_SCRAPE_BODY_MIB": "2",
        },
    ) == render(config, {})


@pytest.mark.parametrize(
    "key,bad",
    [
        pytest.param(key, bad, id=f"{key}-{reason}")
        for key, maximum in (
            ("SCRAPE_SAMPLE_LIMIT", 100000),
            ("SCRAPE_BODY_MIB", 16),
            ("HEALTH_SECONDS", 300),
            ("HEALTH_TIMEOUT_SECONDS", 60),
            ("HEALTH_RETRIES", 10),
        )
        for reason, bad in (
            ("zero", "0"),
            ("negative", "-1"),
            ("above-max", str(maximum + 1)),
            ("space", " 2"),
            ("newline", "2\n"),
            ("unicode", "٢"),
            ("too-long", "9" * 1000),
            ("marker", "private-test-marker"),
            ("null", None),
            ("boolean", True),
        )
    ],
)
def test_bad_policy_numbers_are_rejected_without_echoing_values(config, key, bad):
    with pytest.raises(ValueError) as error:
        render(config, {"OMK_METRICS_" + key: bad})
    assert str(error.value) == "Invalid monitoring setting: " + key


@pytest.mark.parametrize("samples,body", [(1, 1), (100000, 16)])
def test_scrape_limit_endpoints_are_accepted(config, samples, body):
    files = render(
        config,
        {
            "OMK_METRICS_SCRAPE_SAMPLE_LIMIT": str(samples),
            "OMK_METRICS_SCRAPE_BODY_MIB": str(body),
        },
    )
    job = json.loads(files["prometheus.json"])["scrape_configs"][1]
    assert job["sample_limit"] == samples
    assert job["body_size_limit"] == f"{body}MB"


@pytest.mark.parametrize(
    "interval,timeout,retries", [(1, 1, 1), (300, 60, 10), (2, 1, 1), (30, 5, 3)]
)
def test_health_policy_does_not_change_tool_configuration(
    config, interval, timeout, retries
):
    assert render(
        config,
        {
            "OMK_METRICS_HEALTH_SECONDS": str(interval),
            "OMK_METRICS_HEALTH_TIMEOUT_SECONDS": str(timeout),
            "OMK_METRICS_HEALTH_RETRIES": str(retries),
        },
    ) == render(config, {})

"""Check generated monitoring configuration with the pinned real tool binaries."""

import argparse
import json
import os
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from ipaddress import IPv4Network
from pathlib import Path
from uuid import uuid4

from omk.observability.monitoring_config import render

ROOT = Path(__file__).resolve().parents[2]
IMAGES = json.loads(
    (ROOT / "deploy/metrics/artifacts.json").read_text(encoding="utf-8")
)["images"]
PROMETHEUS = IMAGES["prometheus"]["image"]
TELEGRAF = IMAGES["telegraf"]["image"]
PYTHON = next(
    line.split()[1]
    for line in (ROOT / "deploy/api/Dockerfile")
    .read_text(encoding="utf-8")
    .splitlines()
    if line.startswith("FROM python:")
)


def execute(args, **kwargs):
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=180, check=False, **kwargs
    )
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr)[-2000:])
    return result.stdout


@contextmanager
def mock_game(network, project, parent) -> Generator[str]:
    """Synthetic HTTP metrics, not a Minecraft/gameplay acceptance."""
    fixture = ROOT / "tests/fixtures/monitoring_exporter.py"
    name = project + "-fake-game"
    container = execute(
        [
            "docker",
            "create",
            "--name",
            name,
            "--label",
            "omkality.monitoring.check=" + project,
            "--network",
            network,
            "--network-alias",
            "dj2",
            "--cgroup-parent",
            parent,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--cpus",
            "0.25",
            "--memory",
            "64m",
            "--pids-limit",
            "32",
            "--log-driver",
            "local",
            "--log-opt",
            "max-size=1m",
            "--log-opt",
            "max-file=2",
            "--mount",
            f"type=bind,source={fixture},target=/fake_exporter.py,readonly",
            PYTHON,
            "python",
            "/fake_exporter.py",
        ]
    ).strip()
    try:
        execute(["docker", "start", name])
        yield container
    finally:
        row = json.loads(execute(["docker", "inspect", name]))[0]
        assert row["Config"]["Labels"]["omkality.monitoring.check"] == project
        execute(["docker", "rm", "--force", name])


def check_health_policy(compose):
    containers = compose("ps", "-q", "prometheus", "agent").split()
    assert len(containers) == 2
    for row in json.loads(execute(["docker", "inspect", *containers])):
        policy = row["Config"]["Healthcheck"]
        assert policy["Interval"] == 2_000_000_000
        assert policy["Timeout"] == 1_000_000_000
        assert policy["Retries"] == 1
        assert row["State"]["Health"]["Status"] == "healthy"


def service_labels(query, parent):
    labels = {}
    path = "/cgroups/" + parent.lstrip("/")
    for metric in ("omk_service_cpu_vcpus", "omk_service_memory_bytes"):
        rows = query(f'{metric}{{service="dj2"}}')
        if len(rows) != 1 or rows[0]["metric"].get("path") != path:
            return None
        labels[metric] = rows[0]["metric"]
    return labels


def _console_sample(folder, service, tps, offset=0):
    pending = folder / f"{service}.tmp"
    pending.write_text(
        f"omk_console,service={service} tps={tps},sampled_seconds={int(time.time()) + offset}\n",
        encoding="ascii",
    )
    pending.chmod(0o644)
    pending.replace(folder / f"{service}.lp")


def _console_tps(query, at=None):
    rows = query('omk_game_tps{job="host"}', at)
    values = {row["metric"]["service"]: float(row["value"][1]) for row in rows}
    assert len(rows) == len(values)
    return values


def _exercise_tps(query, wait, samples):
    print("Monitoring smoke: shared TPS including genuine zero", flush=True)
    wait(
        lambda: (
            len(rows := query('omk_game_tps{job="dj2"}')) == 1
            and rows[0]["value"][1] == "0"
        )
    )
    fresh = {"cte2": 0.0, "horizon": 17.5, "pumpkin": 20.0}
    for service, tps in fresh.items():
        _console_sample(samples, service, tps)
    wait(lambda: _console_tps(query) == fresh)
    at = time.time()
    hosts = query("count by (host) (omk_game_tps)", at)
    assert len(hosts) == 1 and hosts[0]["metric"].get("host")
    assert int(hosts[0]["value"][1]) == 4
    assert _console_tps(query, at) == fresh
    print("Monitoring smoke: stale and future files leave gaps", flush=True)
    _console_sample(samples, "cte2", 7.0, offset=-120)
    _console_sample(samples, "pumpkin", 8.0, offset=120)
    _console_sample(samples, "horizon", 19.5)
    wait(lambda: _console_tps(query) == {"horizon": 19.5})
    return at, fresh


def exercise_runtime(compose, query, wait, target_is, start_game, parent, samples):
    samples.mkdir()
    samples.chmod(0o755)
    compose("up", "-d", "--build", "--wait", "--wait-timeout", "90")
    check_health_policy(compose)
    print("Monitoring smoke: host metrics", flush=True)
    wait(lambda: bool(query("mem_total")))
    wait(lambda: bool(query('disk_free{path="/storage/project"}')))
    print("Monitoring smoke: unreachable game", flush=True)
    wait(lambda: target_is("dj2", "0"))
    assert query("omk_game_online") == []  # Unreachable game is not zero online.
    with start_game() as first:
        print("Monitoring smoke: shared dimension types", flush=True)
        wait(lambda: target_is("dj2", "1"))
        wait(
            lambda: bool(
                query(
                    'mc_dimension_tick_seconds_count{dimension="2",dimension_type="-11"}'
                )
            )
        )
        unknown = query('mc_dimension_tick_seconds_count{dimension_type="-27"}')
        assert unknown and "dimension" not in unknown[0]["metric"]
        assert query("mc_dimension_chunks_loaded") == []
        wait(
            lambda: (
                len(rows := query("omk_game_online")) == 1
                and rows[0]["value"][1] == "2"
            )
        )
        wait(lambda: service_labels(query, parent))
        binding = service_labels(query, parent)
        assert binding
        at, fresh = _exercise_tps(query, wait, samples)
        before = query("mem_total", at)
        assert before and float(before[0]["value"][1]) > 0
        compose("up", "-d", "--no-deps", "--force-recreate", "prometheus")
        print("Monitoring smoke: historical sample after recreate", flush=True)
        wait(lambda: query("mem_total", at) == before)
        assert _console_tps(query, at) == fresh
        compose("stop", "agent")
        print("Monitoring smoke: stopped source", flush=True)
        wait(lambda: target_is("host", "0"))
        # Raw/recording history can survive restart before the next good scrape.
        wait(lambda: query("mem_total and on(job,instance) (up == 1)") == [])
        wait(lambda: not _console_tps(query))
        compose("up", "-d", "--wait", "--wait-timeout", "90")
        check_health_policy(compose)
        print("Monitoring smoke: recovered source", flush=True)
        wait(lambda: bool(query("mem_total")))
        _console_sample(samples, "cte2", 18.0)
        wait(lambda: _console_tps(query) == {"cte2": 18.0})
    print("Monitoring smoke: no game or service sample between containers", flush=True)
    wait(lambda: target_is("dj2", "0"))
    wait(lambda: query("omk_game_online") == [])
    wait(
        lambda: (
            query('{__name__=~"omk_service_(cpu_vcpus|memory_bytes)",service="dj2"}')
            == []
        )
    )
    with start_game() as second:
        assert first != second
        wait(lambda: target_is("dj2", "1"))
        wait(lambda: service_labels(query, parent) == binding)
        wait(lambda: bool(query("omk_game_online")))
        assert query("mem_total", at) == before
        print(
            "Monitoring smoke: recreated game kept service and cgroup labels",
            flush=True,
        )


def runtime_overlay(folder, metrics_subnet, admin_subnet):
    overlay = folder / "compose.smoke.yaml"
    overlay.write_text(
        "services:\n  prometheus:\n    ports: !override\n"
        "      - target: 9090\n        host_ip: 127.0.0.1\n"
        + (
            "networks:\n"
            f"  metrics:\n    ipam:\n      config:\n        - subnet: {metrics_subnet}\n"
            f"  admin:\n    ipam:\n      config:\n        - subnet: {admin_subnet}\n"
            if metrics_subnet and admin_subnet
            else ""
        ),
        encoding="utf-8",
    )
    return overlay


def runtime_error(error, compose, opener, origin):
    diagnostics = compose("logs", "--no-color", "--tail", "12")
    if origin:
        try:
            with opener.open(f"{origin}/api/v1/targets", timeout=5) as response:
                targets = json.load(response)["data"]["activeTargets"]
                diagnostics += json.dumps(
                    [
                        {"job": target["labels"]["job"], "error": target["lastError"]}
                        for target in targets
                    ]
                )
        except OSError:
            pass
    return str(error) + "\n" + diagnostics[-2500:]


def configure_cgroup(source, identity):
    driver, version = execute(
        ["docker", "info", "--format", "{{.CgroupDriver}} {{.CgroupVersion}}"]
    ).split()
    if version != "2" or driver not in {"cgroupfs", "systemd"}:
        raise RuntimeError("Monitoring smoke requires Docker with cgroup v2")
    print(f"Monitoring smoke: cgroup v2 with {driver}", flush=True)
    parent = (
        f"/omk-monitoring-check-{identity}"
        if driver == "cgroupfs"
        else f"omkmonitoring{identity}.slice"
    )
    profile = json.loads(source.read_bytes())
    profile["services"]["dj2"]["cgroup"] = parent.lstrip("/")
    source.write_text(json.dumps(profile), encoding="utf-8")
    return parent


def check_runtime(source, subnets):
    identity = uuid4().hex
    project = "omk-monitoring-check-" + identity
    parent = configure_cgroup(source, identity)
    network = project + "-game"
    game_subnet, metrics_subnet, admin_subnet = subnets or (None, None, None)
    overlay = runtime_overlay(source.parent, metrics_subnet, admin_subnet)
    samples = source.parent / "console-tps"
    origin = None
    environment = {
        **os.environ,
        "OMK_METRICS_CONFIG": str(source),
        "OMK_METRICS_GAME_NETWORK": network,
        "OMK_METRICS_INTERVAL_SECONDS": "5",
        "OMK_METRICS_CONSOLE_TPS_DIR": str(samples),
        "OMK_METRICS_HEALTH_SECONDS": "2",
        "OMK_METRICS_HEALTH_TIMEOUT_SECONDS": "1",
        "OMK_METRICS_HEALTH_RETRIES": "1",
    }
    command = [
        "docker",
        "compose",
        "--project-name",
        project,
        "-f",
        str(ROOT / "deploy/metrics/compose.yaml"),
        "-f",
        str(ROOT / "deploy/metrics/compose.console-tps.yaml"),
        "-f",
        str(overlay),
    ]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def compose(*args):
        nonlocal origin
        output = execute([*command, *args], env=environment)
        # Restart can reassign a dynamically published port.
        if args[0] in {"up", "restart"}:
            bound = execute(
                [*command, "port", "prometheus", "9090"], env=environment
            ).strip()
            if not bound.startswith("127.0.0.1:"):
                raise RuntimeError("Unexpected monitoring smoke loopback bind")
            origin = "http://" + bound
        return output

    def query(expression, at=None):
        params = {"query": expression}
        if at is not None:
            params["time"] = str(at)
        url = f"{origin}/api/v1/query?" + urllib.parse.urlencode(params)
        with opener.open(url, timeout=5) as response:
            value = json.load(response)
        assert value["status"] == "success"
        return value["data"]["result"]

    def wait(predicate):
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                if predicate():
                    return
            except OSError:
                pass
            time.sleep(1)
        raise RuntimeError("Monitoring runtime condition did not arrive")

    def target_is(job, value):
        rows = query(f'up{{job="{job}"}}')
        return bool(rows) and rows[0]["value"][1] == value

    execute(
        [
            "docker",
            "network",
            "create",
            *(["--subnet", str(game_subnet)] if game_subnet else []),
            "--internal",
            "--label",
            "omkality.monitoring.check=" + identity,
            network,
        ]
    )
    try:
        exercise_runtime(
            compose,
            query,
            wait,
            target_is,
            lambda: mock_game(network, project, parent),
            parent,
            samples,
        )
    except Exception as error:
        raise RuntimeError(runtime_error(error, compose, opener, origin)) from error
    finally:
        compose("down", "--volumes", "--timeout", "10")
        row = json.loads(execute(["docker", "network", "inspect", network]))[0]
        assert row["Labels"]["omkality.monitoring.check"] == identity
        execute(["docker", "network", "rm", network])


def check_tsdb_guard(common):
    result = subprocess.run(
        [
            *common,
            "--user",
            "65534:65534",
            "--env",
            "OMK_METRICS_TSDB_BUDGET_MIB=2048",
            "--mount",
            f"type=bind,source={ROOT / 'deploy/metrics/tsdb-budget.sh'},target=/run/tsdb-budget.sh,readonly",
            "--entrypoint",
            "/bin/sh",
            PROMETHEUS,
            "/run/tsdb-budget.sh",
            "--version",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert (
        result.returncode == 1 and "dedicated writable ext4 filesystem" in result.stderr
    )


def main():
    """Run pinned monitoring binaries and confirm scrape/retention via loopback."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--subnets",
        nargs=3,
        type=IPv4Network,
        metavar=("GAME", "METRICS", "ADMIN"),
        help="Free IPv4 subnets for the three isolated smoke-test bridges",
    )
    args = parser.parse_args()
    config = json.loads((ROOT / "deploy/metrics/config.example.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix="omk-monitoring-check-") as directory:
        folder = Path(directory)
        # This contains only synthetic configuration, shared with unprivileged
        # container users. POSIX TemporaryDirectory otherwise uses mode 0700.
        folder.chmod(0o755)
        for name, value in render(config, {}).items():
            target = folder / name
            target.write_text(value, encoding="utf-8", newline="\n")
            target.chmod(0o644)
        source = folder / "source.json"
        source.write_text(json.dumps(config), encoding="utf-8")
        source.chmod(0o644)
        metrics = ROOT / "deploy/metrics"
        assert (metrics / "Dockerfile.agent").read_text(encoding="utf-8").split()[
            1
        ] == TELEGRAF
        assert (metrics / "Dockerfile.configure").read_text(encoding="utf-8").split()[
            1
        ] == PYTHON
        compose = json.loads(
            execute(
                [
                    "docker",
                    "compose",
                    "-f",
                    str(ROOT / "deploy/metrics/compose.yaml"),
                    "-f",
                    str(ROOT / "deploy/metrics/compose.bounded.yaml"),
                    "config",
                    "--format",
                    "json",
                ],
                env={
                    **os.environ,
                    "OMK_METRICS_CONFIG": str(source),
                    "OMK_METRICS_GAME_NETWORK": "omk-validation-only",
                    "OMK_METRICS_TSDB_VOLUME": "omk-validation-tsdb",
                    "OMK_METRICS_TSDB_BUDGET_MIB": "2048",
                },
            )
        )
        assert set(compose["services"]) == {"configure", "prometheus", "agent"}
        assert compose["volumes"]["tsdb"] == {
            "name": "omk-validation-tsdb",
            "external": True,
        }
        assert compose["services"]["prometheus"]["entrypoint"] == [
            "/bin/sh",
            "/run/tsdb-budget.sh",
        ]
        assert set(compose["services"]["agent"]["networks"]) == {"metrics"}
        probe = next(
            v
            for v in compose["services"]["agent"]["volumes"]
            if v["target"] == "/storage/project"
        )
        assert probe["type"] == "volume" and probe["source"] == "filesystem_probe"
        assert compose["networks"]["metrics"]["internal"]
        assert set(compose["services"]["prometheus"]["networks"]) == {
            "metrics",
            "game",
            "admin",
        }
        for service in compose["services"].values():
            assert service["read_only"] and service["cap_drop"] == ["ALL"]
            assert not service.get("privileged") and not service.get("pid")
            assert compose["services"]["prometheus"]["image"] == PROMETHEUS
        assert all("docker.sock" not in v.get("source", "") for v in service["volumes"])
        assert all(
            port["host_ip"] == "127.0.0.1"
            for service in compose["services"].values()
            for port in service.get("ports", [])
        )
        common = [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--cpus",
            "1",
            "--memory",
            "128m",
            "--tmpfs",
            "/tmp:rw,nosuid,size=32m,mode=1777",
            "--mount",
            f"type=bind,source={folder},target=/etc/omk-metrics,readonly",
        ]
        check_tsdb_guard(common)
        execute(
            [
                *common,
                "--entrypoint",
                "promtool",
                PROMETHEUS,
                "check",
                "config",
                "/etc/omk-metrics/prometheus.json",
            ]
        )
        execute(
            [
                *common,
                "--mount",
                f"type=bind,source={ROOT / 'tests/fixtures/monitoring-rules.json'},target=/rules.json,readonly",
                "--entrypoint",
                "promtool",
                PROMETHEUS,
                "test",
                "rules",
                "/rules.json",
            ]
        )
        execute(
            [
                *common,
                "--entrypoint",
                "telegraf",
                TELEGRAF,
                "--config",
                "/etc/omk-metrics/telegraf.conf",
                "--input-filter",
                "cpu",
                "--test",
            ]
        )
        check_runtime(source, args.subnets)
    print("Monitoring config/rules, TSDB guard, history and cgroup bindings passed")


if __name__ == "__main__":
    main()

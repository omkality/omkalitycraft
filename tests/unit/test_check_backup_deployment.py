"""Exercise the VPS collector with local units, Python modules and backup receipts."""

import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.release import check_backup_deployment as check


@pytest.mark.parametrize(
    ("profile", "base", "prefix"),
    [
        ("dj2", "omk-hourly-backup", "OMK_HOURLY_"),
        ("cte2", "omk-profile-backup@cte2", "OMK_PROFILE_"),
        ("horizon", "omk-profile-backup@horizon", "OMK_PROFILE_"),
    ],
)
def test_service_uses_last_environment_file(
    tmp_path, monkeypatch, profile, base, prefix
):
    root = tmp_path.resolve()
    monkeypatch.setattr(check, "CONFIG", root)
    operator = root / ".omk-admin" / "operator.json"
    python = root / "venv" / "python"
    code = root / "current"
    source = (
        f'{prefix}PYTHON="{python.as_posix()}"\n'
        f'{prefix}OPERATOR="{operator.as_posix()}"\n'
        f'PYTHONPATH="{code.as_posix()}"\n'
        "VIRTUAL_ENV=unused\nIGNORED=private\n"
    )
    files = {"profile-backup.env": source}
    server = profile
    if profile == "dj2":
        server = "${OMK_HOURLY_SERVER}"
        files = {
            "hourly-backup.env": "PYTHONPATH=old\nOMK_HOURLY_SERVER=dj2\n",
            "hourly-dj2-runtime.env": "PYTHONPATH=intermediate\nOMK_HOURLY_PYTHON=old\n",
            "hourly-dj2-current.env": source,
        }
    for name, body in files.items():
        (root / name).write_text(body, encoding="utf-8")
    properties = {
        "Type": "oneshot",
        "ExecStart": (
            "{ path=/usr/bin/env ; argv[]="
            f"/usr/bin/env ${{{prefix}PYTHON}} -m omk.owner.hourly_backups "
            f"--config ${{{prefix}OPERATOR}} --server {server} hybrid ; "
            "ignore_errors=no }"
        ),
        "Environment": "PYTHONPATH=unit-default",
        "UnsetEnvironment": "VIRTUAL_ENV PYTHONPATH=old",
    }

    def show(unit, prop):
        if unit == base + ".timer":
            assert prop == "ActiveState"
            return "ActiveState=active"
        assert unit == base + ".service"
        if prop == "EnvironmentFiles":
            return "\n".join(
                f"EnvironmentFiles={root / name} (ignore_errors=no)" for name in files
            )
        return f"{prop}={properties[prop]}"

    monkeypatch.setattr(check, "_show", show)
    unit, env, folder = check._settings(profile)
    assert unit == base + ".service"
    assert folder == operator.parent / "hourly-backups" / profile
    assert env == {
        prefix + "PYTHON": python.as_posix(),
        prefix + "OPERATOR": operator.as_posix(),
        "PYTHONPATH": code.as_posix(),
        **({"OMK_HOURLY_SERVER": "dj2"} if profile == "dj2" else {}),
    }
    properties["ExecStart"] = properties["ExecStart"].replace(
        "--server " + server, "--server pumpkin"
    )
    with pytest.raises(ValueError):
        check._settings(profile)


@pytest.mark.parametrize("profile", ["dj2", "cte2", "horizon"])
def test_settings_reject_a_unit_bound_to_another_server(tmp_path, monkeypatch, profile):
    prefix = "OMK_HOURLY_" if profile == "dj2" else "OMK_PROFILE_"
    server = "${OMK_HOURLY_SERVER}" if profile == "dj2" else "dj2"
    env = {
        prefix + "PYTHON": sys.executable,
        prefix + "OPERATOR": str(tmp_path / ".omk-admin" / "operator.json"),
        "OMK_HOURLY_SERVER": "cte2",
    }
    props = {
        "ActiveState": "active",
        "Type": "oneshot",
        "ExecStart": (
            "{ path=/usr/bin/env ; argv[]="
            f"/usr/bin/env ${{{prefix}PYTHON}} -m omk.owner.hourly_backups "
            f"--config ${{{prefix}OPERATOR}} --server {server} hybrid ; "
            "ignore_errors=no }"
        ),
    }
    monkeypatch.setattr(check, "_prop", lambda unit, name: props[name])
    monkeypatch.setattr(check, "_environment", lambda unit, prefix: env)
    with pytest.raises(ValueError):
        check._settings(profile)


@pytest.mark.parametrize("shadow", [False, True])
def test_runtime_imports_modules_from_selected_pythonpath(
    tmp_path, monkeypatch, shadow
):
    code = tmp_path / "synthetic release"
    code.mkdir()
    revision = "a" * 40
    (code / "DJ2-HYBRID-REVISION").write_text(revision + "\n", encoding="ascii")
    hashes = {}
    for name in check.MODULES:
        path = code.joinpath(*name.split(".")).with_suffix(".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        body = f"NAME = {name!r}\n".encode()
        path.write_bytes(body)
        hashes[name] = hashlib.sha256(body).hexdigest()
    if shadow:
        # A stale module in WorkingDirectory wins over PYTHONPATH with python -m.
        conflict = tmp_path.joinpath(*check.MODULES[0].split(".")).with_suffix(".py")
        conflict.parent.mkdir(parents=True)
        conflict.write_text("OLD = True\n", encoding="ascii")

    def local_python(argv, **kwargs):
        # Replace Linux runuser/env but execute the actual probe in a clean Python.
        index = argv.index(sys.executable)
        assert argv[:index] == [
            "runuser",
            "-u",
            "owner",
            "--",
            "/usr/bin/env",
            "-i",
            "PATH=/usr/bin:/bin",
            f"PYTHONPATH={code}",
        ]
        assert argv[index + 1 : index + 4] == ["-B", "-c", check.PROBE]
        assert kwargs["cwd"] == str(tmp_path)
        env = {"PYTHONPATH": str(code)}
        if os.name == "nt":
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
        return subprocess.check_output(
            [sys.executable, "-S", *argv[index + 1 :]], env=env, **kwargs
        )

    props = {"User": "owner", "WorkingDirectory": str(tmp_path)}
    monkeypatch.setattr(check, "_prop", lambda unit, name: props[name])
    monkeypatch.setattr(
        check,
        "subprocess",
        SimpleNamespace(check_output=local_python, PIPE=subprocess.PIPE),
    )
    env = {"OMK_PROFILE_PYTHON": sys.executable, "PYTHONPATH": str(code)}
    if shadow:
        with pytest.raises(subprocess.CalledProcessError):
            check._runtime("omk-profile-backup@cte2.service", env)
        return
    result = check._runtime("omk-profile-backup@cte2.service", env)
    assert result == {"revision": revision, "modules": hashes}


@pytest.mark.parametrize(
    "case",
    [
        "complete",
        "skipped",
        "stale",
        "mismatched",
        "late",
        "not_ready",
        "wrong_snapshot",
    ],
)
def test_receipt_requires_fresh_completed_slot_and_latest_snapshot(tmp_path, case):
    slot = datetime(2026, 12, 30, 12, 30, tzinfo=UTC)
    after = int(slot.timestamp()) + (1 if case == "stale" else -60)
    previous = (slot - timedelta(minutes=30)).isoformat()
    done = slot + timedelta(seconds=42)
    snapshot = "b" * 64
    run = {"stage": "complete", "time": done.isoformat()}
    hybrid = {**run, "slot": slot.isoformat()}
    latest = {**hybrid, "snapshot": snapshot, "mirror_ready": case != "not_ready"}
    kept = [snapshot]
    if case == "skipped":
        run["stage"] = "duplicate_half"
    if case == "mismatched":
        hybrid["slot"] = previous
    if case == "late":
        run["time"] = (slot + timedelta(minutes=30)).isoformat()
    if case == "wrong_snapshot":
        kept.append("c" * 64)
    (tmp_path / "restic").mkdir()
    for name, content in (
        ("run.json", run),
        ("hybrid.json", hybrid),
        ("restic-latest.json", latest),
        ("restic/ledger.json", {"kept": kept}),
    ):
        (tmp_path / name).write_text(json.dumps(content), encoding="utf-8")
    if case == "complete":
        assert check._receipt(tmp_path, after) == {
            "slot": int(slot.timestamp()),
            "completed": int(done.timestamp()),
            "snapshot": snapshot,
        }
    else:
        with pytest.raises(ValueError):
            check._receipt(tmp_path, after)


@pytest.mark.parametrize("difference", [None, "revision", "modules", "failed_unit"])
def test_collect_requires_all_three_matching_successful_services(
    monkeypatch, difference
):
    seen = []

    def runtime(unit, env):
        seen.append(unit)
        revision = "b" if unit == "cte2" and difference == "revision" else "a"
        digest = "d" if unit == "horizon" and difference == "modules" else "c"
        return {"revision": revision * 40, "modules": {"worker": digest * 64}}

    def prop(unit, key):
        if unit == "horizon" and difference == "failed_unit" and key == "Result":
            return "exit-code"
        return {"ActiveState": "inactive", "Result": "success", "ExecMainStatus": "0"}[
            key
        ]

    monkeypatch.setattr(check, "_settings", lambda name: (name, {}, Path(name)))
    monkeypatch.setattr(check, "_runtime", runtime)
    monkeypatch.setattr(check, "_receipt", lambda folder, after: {"slot": after})
    monkeypatch.setattr(check, "_timer_run", lambda unit: {}, raising=False)
    monkeypatch.setattr(check, "_prop", prop)
    if difference:
        with pytest.raises(ValueError):
            check.collect(123)
    else:
        proof = check.collect(123)
        assert proof["after"] == 123
        assert set(proof["profiles"]) == {"dj2", "cte2", "horizon"}
        assert all(result["slot"] == 123 for result in proof["profiles"].values())
    assert sorted(seen) == ["cte2", "dj2", "horizon"]


@pytest.mark.parametrize(
    "target", ["omk-profile-backup@cte2.service", "unrelated.service"]
)
def test_systemd_timer_must_target_the_checked_unit(monkeypatch, target):
    def bus(args, **kwargs):
        assert args[0] == "busctl"
        timer = args[-1] == "Unit"
        suffix = "timer" if timer else "service"
        assert any(
            arg.endswith("omk_2dprofile_2dbackup_40cte2_2e" + suffix) for arg in args
        )
        values = [10, target] if timer else [12, 14]
        return "\n".join(json.dumps({"data": v}) for v in values)

    monkeypatch.setattr(check.subprocess, "check_output", bus)
    if target == "unrelated.service":
        with pytest.raises(ValueError):
            check._timer_run("omk-profile-backup@cte2.service")
    else:
        assert check._timer_run(target) == {"trigger": 10, "start": 12, "exit": 14}


def test_fourth_timer_requires_its_own_success(monkeypatch):
    def collect_one(profile, after):
        if profile == "pumpkin":
            raise ValueError("No matching live receipt")
        return {"revision": "a" * 40, "modules": {}}

    monkeypatch.setattr(check, "_collect", collect_one)
    assert set(check.collect(123)["profiles"]) == set(check.PROFILES)
    with pytest.raises(ValueError, match="live receipt"):
        check.collect(123, include_pumpkin=True)

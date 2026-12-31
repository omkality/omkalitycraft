"""Collect scheduled backup receipts on the VPS and verify them against Git locally."""

import argparse
import hashlib
import json
import re
import shlex
import subprocess
import time
from datetime import datetime
from pathlib import Path

PROFILES = {"dj2": 0, "cte2": 10, "horizon": 20}
WITH_PUMPKIN = {**PROFILES, "pumpkin": 25}
MODULES = (
    "omk.owner.hourly_backups",
    "omk.owner.native_hybrid",
    "omk.owner.game_adapter",
    "omk.owner.forge_backup_log",
    "omk.owner.horizon_console",
    "omk.owner.dj2_hybrid",
    "omk.backups.dj2_restic",
    "omk.owner.native_daily",
    "omk.labs.recovery.recovery_console",
    "omk.owner.dj2_save",
    "omk.owner.hourly_backup_schedule",
    "omk.backups.dj2_mirror",
    "omk.backups.backup_store",
    "omk.backups.backup_archive",
    "omk.backups.offsite_process",
    "omk.backups.stopped_world_backup",
    "omk.owner.cte2_reset",
    "omk.owner.horizon_reset",
    "omk.owner.pumpkin_backup",
    "omk.owner.operation_windows",
)
CONFIG = Path("/etc/omkalitycraft")
# Run inside the same interpreter, working directory and module search path as python -m.
PROBE = """
import hashlib, importlib, json, sys
from pathlib import Path
modules = {}
roots = set()
for name in sys.argv[1:]:
    mod = importlib.import_module(name)
    path = Path(mod.__file__).resolve(strict=True)
    rel = Path(*name.split('.')).with_suffix('.py')
    root = path.parents[len(rel.parts)-1]
    if path != root / rel:
        raise ValueError(name)
    roots.add(root)
    modules[name] = hashlib.sha256(path.read_bytes()).hexdigest()
root, = roots
revision = (root / 'DJ2-HYBRID-REVISION').read_text(encoding='ascii').strip()
print(json.dumps(dict(revision=revision, modules=modules)))
"""


class _CheckFailed(ValueError):
    """Only contain operator-safe labels, never values from systemd or receipts."""


def _require(condition, label):
    if not condition:
        raise _CheckFailed(label)


def _show(unit, prop):
    return subprocess.check_output(
        ["systemctl", "show", unit, "-p", prop],
        text=True,
        timeout=10,
        stderr=subprocess.PIPE,
    ).strip()


def _prop(unit, prop):
    return _show(unit, prop).removeprefix(prop + "=")


def _environment(unit, prefix):
    keys = {prefix + k for k in ("PYTHON", "SERVER", "OPERATOR")} | {
        "PYTHONPATH",
        "PYTHONHOME",
        "VIRTUAL_ENV",
    }
    env = {}
    for pair in shlex.split(_prop(unit, "Environment")):
        name, _, value = pair.partition("=")
        if name in keys:
            env[name] = value
    # EnvironmentFile overrides Environment. Later drop-ins override the base file.
    lines = _show(unit, "EnvironmentFiles").splitlines()
    _require(lines, unit)
    for line in lines:
        path = Path(line.removeprefix("EnvironmentFiles=").split()[0])
        _require(
            path.parent == CONFIG
            and path.suffix == ".env"
            and path.resolve(strict=True) == path,
            unit,
        )
        for row in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = row.partition("=")
            if sep and name.strip() in keys:
                values = shlex.split(value)
                _require(len(values) == 1, unit)
                env[name.strip()] = values[0]
    for key in shlex.split(_prop(unit, "UnsetEnvironment")):
        name, sep, value = key.partition("=")
        if not sep or env.get(name) == value:
            env.pop(name, None)
    return env


def _settings(profile):
    dj2 = profile == "dj2"
    base = "omk-hourly-backup" if dj2 else "omk-profile-backup@" + profile
    unit = base + ".service"
    prefix = "OMK_HOURLY_" if dj2 else "OMK_PROFILE_"
    _require(
        _prop(base + ".timer", "ActiveState") == "active"
        and _prop(unit, "Type") == "oneshot",
        base,
    )
    command = _prop(unit, "ExecStart")
    argv = command.split("argv[]=")
    _require(len(argv) == 2, unit)
    env = _environment(unit, prefix)
    server = "${OMK_HOURLY_SERVER}" if dj2 else profile
    expected = (
        f"/usr/bin/env ${{{prefix}PYTHON}} -m omk.owner.hourly_backups "
        f"--config ${{{prefix}OPERATOR}} --server {server} hybrid"
    )
    _require(
        argv[1].partition(";")[0].split() == expected.split()
        and (not dj2 or env.get("OMK_HOURLY_SERVER") == "dj2"),
        unit,
    )
    op = Path(env[prefix + "OPERATOR"])
    _require(op.is_absolute() and op.parent.name == ".omk-admin", unit)
    return unit, env, op.parent / "hourly-backups" / profile


def _runtime(unit, env):
    python = env[
        "OMK_HOURLY_PYTHON"
        if unit == "omk-hourly-backup.service"
        else "OMK_PROFILE_PYTHON"
    ]
    _require(Path(python).is_absolute(), unit)
    user = _prop(unit, "User")
    args = [] if user in ("", "root", "0") else ["runuser", "-u", user, "--"]
    args.extend(["/usr/bin/env", "-i", "PATH=/usr/bin:/bin"])
    args.extend(
        k + "=" + v
        for k, v in env.items()
        if k in {"PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV"}
    )
    result = subprocess.check_output(
        [*args, python, "-B", "-c", PROBE, *MODULES],
        cwd=_prop(unit, "WorkingDirectory") or "/",
        timeout=25,
        stderr=subprocess.PIPE,
    )
    return json.loads(result)


def _receipt(folder, after):
    def read(name):
        return json.loads((folder / name).read_bytes())

    run, hybrid, latest = (
        read(name) for name in ("run.json", "hybrid.json", "restic-latest.json")
    )
    slot = int(datetime.fromisoformat(latest["slot"]).timestamp())
    times = [
        int(datetime.fromisoformat(item["time"]).timestamp())
        for item in (run, hybrid, latest)
    ]
    _require(
        all(item["stage"] == "complete" for item in (run, hybrid, latest))
        and hybrid["slot"] == latest["slot"]
        and after <= slot <= min(times)
        and max(times) < slot + 1800,
        "Incomplete or stale backup: " + folder.name,
    )
    snapshot = latest["snapshot"]
    ids = read("restic/ledger.json")["kept"]
    _require(
        latest.get("mirror_ready") is True
        and re.fullmatch("[0-9a-f]{64}", snapshot)
        and ids
        and ids[-1] == snapshot,
        "Unconfirmed Restic snapshot: " + folder.name,
    )
    return {"slot": slot, "completed": max(times), "snapshot": snapshot}


def _timer_run(unit):
    # D-Bus exposes integer microseconds independent of the host locale or DST.
    def fields(name, interface, *keys):
        escaped = re.sub(r"[^a-zA-Z0-9]", lambda m: f"_{ord(m[0]):02x}", name)
        raw = subprocess.check_output(
            [
                "busctl",
                "--system",
                "--json=short",
                "get-property",
                "org.freedesktop.systemd1",
                "/org/freedesktop/systemd1/unit/" + escaped,
                "org.freedesktop.systemd1." + interface,
                *keys,
            ],
            timeout=10,
            text=True,
            stderr=subprocess.PIPE,
        )
        return [json.loads(line)["data"] for line in raw.splitlines()]

    timer = unit.removesuffix(".service") + ".timer"
    trigger, target = fields(timer, "Timer", "LastTriggerUSec", "Unit")
    _require(target == unit, timer)
    start, end = fields(
        unit, "Service", "ExecMainStartTimestamp", "ExecMainExitTimestamp"
    )
    return {"trigger": trigger, "start": start, "exit": end}


def _collect(profile, after):
    unit, env, folder = _settings(profile)
    result = _runtime(unit, env)
    result.update(_receipt(folder, after))
    result.update(_timer_run(unit))
    _require(
        _prop(unit, "ActiveState") == "inactive"
        and _prop(unit, "Result") == "success"
        and _prop(unit, "ExecMainStatus") == "0",
        unit,
    )
    return result


def _installed_revision(profiles: dict) -> str:
    """One deployment record must identify one installed Git commit."""
    installed = profiles["dj2"]["revision"]
    _require(
        all(row["revision"] == installed for row in profiles.values()),
        "У профилей разные коммиты. Нельзя зарегистрировать одну общую выкладку.",
    )
    return installed


def collect(after: int, *, include_pumpkin=False) -> dict:
    """Read systemd and private receipts without running a backup or game command."""
    expected = WITH_PUMPKIN if include_pumpkin else PROFILES
    profiles = {name: _collect(name, after) for name in expected}
    _installed_revision(profiles)
    for name in profiles.keys() - {"dj2"}:
        _require(
            profiles[name]["modules"] == profiles["dj2"]["modules"],
            f"Различаются хеши модулей DJ2 и {name}.",
        )
    return {
        "schema": 2,
        "after": after,
        "checked": int(time.time()),
        "profiles": profiles,
    }


def _expected(revision):
    _require(re.fullmatch(r"[a-f0-9]{40}", revision), "Invalid Git revision")
    hashes = {}
    for module in MODULES:
        path = module.replace(".", "/") + ".py"
        blob = subprocess.check_output(
            ["git", "--no-replace-objects", "cat-file", "blob", f"{revision}:{path}"],
            cwd=Path(__file__).resolve().parents[2],
            timeout=10,
            stderr=subprocess.PIPE,
        )
        hashes[module] = hashlib.sha256(blob).hexdigest()
    return hashes


def _unique(items):
    result = dict(items)
    _require(len(result) == len(items), "Duplicate fields in backup proof")
    return result


def verify_proof(revision: str, proof: Path) -> tuple[str, dict[str, str]]:
    """Compare code with the reference and return the installed SHA and code digests."""
    try:
        data = json.loads(proof.read_bytes(), object_pairs_hook=_unique)
        rows = data["profiles"]
        after, checked = data["after"], data["checked"]
        _require(
            data["schema"] == 2
            and isinstance(rows, dict)
            and rows.keys() in (PROFILES.keys(), WITH_PUMPKIN.keys()),
            "Expected DJ2, CTE2, Horizon and optionally Pumpkin",
        )
        _require(
            type(checked) is int
            and type(after) is int
            and 0 < after <= checked
            and 0 <= time.time() - checked <= 3600,
            "Stale backup proof",
        )
        installed = _installed_revision(rows)
        expected = _expected(installed)
        hashes = {}
        for profile, row in rows.items():
            offset = WITH_PUMPKIN[profile]
            _require(
                row["modules"] == expected,
                f"Нарушена целостность модулей {profile} относительно установленного коммита.",
            )
            slot, completed = row["slot"], row["completed"]
            trigger, start, end = row["trigger"], row["start"], row["exit"]
            _require(
                type(slot) is int
                and type(completed) is int
                and after <= slot <= completed <= checked
                and slot % 1800 == offset * 60
                and checked - slot < 3600
                and completed < slot + 1800
                and re.fullmatch("[0-9a-f]{64}", row["snapshot"]),
                "Missing or stale backup: " + profile,
            )
            # Receipts are timestamped to the second. A later manual invocation
            # in the same slot must not be paired with an earlier timer event.
            _require(
                all(type(value) is int for value in (trigger, start, end))
                and slot <= trigger // 1_000_000
                and trigger <= start <= trigger + 5_000_000
                and start <= end
                and start // 1_000_000 <= completed <= end // 1_000_000 <= checked,
                "Unconfirmed timer invocation: " + profile,
            )
            manifest = json.dumps(row["modules"], sort_keys=True, separators=(",", ":"))
            hashes[profile] = hashlib.sha256(manifest.encode("ascii")).hexdigest()
        if revision != installed:
            reference = _expected(revision)
            changed = [name for name in MODULES if expected[name] != reference[name]]
            _require(
                not changed,
                "Требуется обновление служб. Изменились модули " + ", ".join(changed),
            )
        return installed, hashes
    except (KeyError, TypeError, subprocess.CalledProcessError) as error:
        raise ValueError("Invalid backup proof or missing Git revision") from error


def main() -> None:
    """Emit a private proof on the VPS only after successful scheduled snapshots."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--include-pumpkin", action="store_true")
    parser.add_argument(
        "--after", required=True, type=int, help="Unix time of activation on the VPS"
    )
    args = parser.parse_args()
    try:
        _require(0 < args.after <= time.time(), "Invalid activation time")
        result = collect(args.after, include_pumpkin=args.include_pumpkin)
    except _CheckFailed as error:
        parser.exit(1, f"Проверка служб не пройдена. {error}\n")
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        subprocess.SubprocessError,
    ) as error:
        parser.exit(
            1,
            f"Не удалось подтвердить версии и копии трёх служб ({type(error).__name__}).\n",
        )
    print(json.dumps(result))


if __name__ == "__main__":
    main()

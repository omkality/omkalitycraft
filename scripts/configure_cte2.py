"""Apply CTE2 settings and prepare Connectivity for the managed Docker ingress."""

import argparse
import json
import os
import re
import stat
import subprocess
import tempfile
import tomllib
from ipaddress import ip_address
from pathlib import Path

GAME_UID = 10001


def _configuration_file(root: Path, name: str) -> Path:
    path = root / name
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f"Expected a regular file in the server volume: {name}")
    return path


def _toml_settings(path: Path, updates: dict) -> bytes:
    raw = path.read_text(encoding="utf-8")
    for option, value in updates.items():
        raw, count = re.subn(
            rf"^([ \t]*{re.escape(option)}[ \t]*=[ \t]*).*$",
            lambda m, encoded=json.dumps(value, ensure_ascii=False): m[1] + encoded,
            raw,
            flags=re.MULTILINE,
        )
        if count != 1:
            raise ValueError(f"Expected one option {option} in {path.name}")
    tomllib.loads(raw)
    return raw.encode()


def settings_files(root: Path, policy: dict) -> dict[Path, bytes]:
    """Prepare and validate the changes before composing the server configuration."""
    root = root.resolve(strict=True)
    flan = _configuration_file(root, "config/flan/flan_config.json")
    original = json.loads(flan.read_bytes())
    if not set(policy["flan"]).issubset(original):
        raise ValueError("Unexpected Flan config schema")
    return {
        flan: (
            json.dumps(original | policy["flan"], ensure_ascii=False, indent=2) + "\n"
        ).encode(),
        _configuration_file(root, "config/simplebackups-common.toml"): _toml_settings(
            _configuration_file(root, "config/simplebackups-common.toml"),
            policy["simplebackups"],
        ),
        _configuration_file(root, "config/chunkloaders-common.toml"): _toml_settings(
            _configuration_file(root, "config/chunkloaders-common.toml"),
            policy["chunkloaders"],
        ),
    }


def _write(path: Path, payload: bytes) -> None:
    if payload == path.read_bytes():
        return
    original = path.stat()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
            if os.name == "posix":
                os.fchmod(handle.fileno(), stat.S_IMODE(original.st_mode))
                os.fchown(handle.fileno(), original.st_uid, original.st_gid)
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def container_volume(meta: dict, volume_name: str) -> Path:
    """Find the named game volume of the expected unprivileged CTE2 container."""
    volumes = [
        mount
        for mount in meta["Mounts"]
        if mount["Destination"] == "/data"
        and mount["Type"] == "volume"
        and mount["Name"] == volume_name
        and mount["RW"]
    ]
    config = meta["Config"]
    if (
        len(volumes) != 1
        or (config["Labels"] or {}).get("com.omkalitycraft.pack") != "cte2"
        or config["User"] != f"{GAME_UID}:{GAME_UID}"
    ):
        raise ValueError("Unexpected CTE2 container or volume")
    volume = Path(volumes[0]["Source"])
    if volume.resolve(strict=True) != volume or volume.parts[-2:] != (
        volume_name,
        "_data",
    ):
        raise ValueError("Unexpected CTE2 volume path")
    return volume


def _inspect(kind: str, name: str) -> dict:
    result = subprocess.run(
        ["/usr/bin/docker", "inspect", "--type", kind, "--", name],
        capture_output=True,
        check=True,
        timeout=10,
    )
    (info,) = json.loads(result.stdout)
    return info


def _proxy_ip(meta: dict, port: str) -> str:
    bindings = meta["HostConfig"]["PortBindings"]
    if bindings.get("25565/tcp") != [{"HostIp": "127.0.0.1", "HostPort": port}]:
        raise ValueError(
            "CTE2 game port must be published on the proxy's loopback port"
        )
    networks = meta["NetworkSettings"]["Networks"]
    if len(networks) != 1:
        raise ValueError("CTE2 ingress requires one Docker bridge")
    name, endpoint = next(iter(networks.items()))
    network = _inspect("network", name)
    if network["Driver"] != "bridge" or endpoint["NetworkID"] not in {
        "",
        network["Id"],
    }:
        raise ValueError("Unexpected CTE2 Docker bridge")
    # A stopped or newly created container may have no live endpoint address.
    gateways = [
        ip_address(subnet["Gateway"])
        for subnet in network["IPAM"]["Config"]
        if subnet.get("Gateway")
    ]
    ipv4 = [gateway for gateway in gateways if gateway.version == 4]
    if len(ipv4) != 1 or not ipv4[0].is_private or ipv4[0].is_loopback:
        raise ValueError("Expected one private IPv4 gateway for the CTE2 proxy")
    return str(ipv4[0])


def _connectivity_json(raw: bytes) -> dict:
    # Cupboard also accepts the comments emitted by its own configuration writer.
    return json.loads(re.sub(rb"(?m)^[ \t]*//[^\r\n]*", b"", raw))


def connectivity_settings(raw: bytes, proxy_ip: str) -> bytes:
    """Set the deployment's single proxy address, preserving other options."""
    config = _connectivity_json(raw)
    traffic = config["malformedtraffic"]
    proxies = traffic["proxywhitelist"]
    if type(traffic["enabled"]) is not bool or not isinstance(proxies, list):
        raise ValueError("Unexpected Connectivity configuration")
    if proxies == [proxy_ip]:
        return raw
    traffic["proxywhitelist"] = [proxy_ip]
    updated, count = re.subn(
        rb'("proxywhitelist"\s*:\s*)\[[^]]*\]',
        lambda match: match[1] + json.dumps([proxy_ip]).encode(),
        raw,
    )
    if count != 1 or _connectivity_json(updated) != config:
        raise ValueError("Could not update the Connectivity proxy list")
    return updated


def _prepare_connectivity(container: str, volume: str, port: str) -> None:
    meta = _inspect("container", container)
    root = container_volume(meta, volume)
    address = _proxy_ip(meta, port)
    # Docker inspection needs the host operator. Game files belong to the game user.
    os.chdir(root)
    os.setgroups([])
    os.setgid(GAME_UID)
    os.setuid(GAME_UID)
    if not any(Path("mods").glob("connectivity-*.jar")):
        return
    path = Path("config/connectivity.json")
    if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("The CTE2 server pack must supply config/connectivity.json")
    original = path.read_bytes()
    updated = connectivity_settings(original, address)
    if updated != original:
        if meta["State"]["Running"]:
            raise RuntimeError(
                "The CTE2 container must be stopped to update Connectivity"
            )
        _write(path, updated)
    print("CTE2 Connectivity proxy configured")


def main() -> None:
    """Apply the validated policy without replacing unrelated server options."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path, nargs="?")
    parser.add_argument("policy", type=Path, nargs="?")
    parser.add_argument(
        "--connectivity-for",
        nargs=3,
        metavar=("CONTAINER", "VOLUME", "LOOPBACK_PORT"),
        help="prepare the proxy settings before starting the managed CTE2 container",
    )
    args = parser.parse_args()
    if args.connectivity_for:
        if args.volume is not None or args.policy is not None:
            parser.error("--connectivity-for takes the container, volume name and port")
        _prepare_connectivity(*args.connectivity_for)
        return
    if args.volume is None or args.policy is None:
        parser.error("provide the game volume path and server policy")
    files = settings_files(args.volume, json.loads(args.policy.read_bytes()))
    for path, data in files.items():
        _write(path, data)
    print("CTE2 server settings applied", len(files))


if __name__ == "__main__":
    main()

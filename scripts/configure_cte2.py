"""Apply the CTE2 server settings to a stopped game volume."""

import argparse
import json
import os
import re
import stat
import tempfile
import tomllib
from pathlib import Path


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


def main() -> None:
    """Apply the validated policy without replacing unrelated server options."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("volume", type=Path)
    parser.add_argument("policy", type=Path)
    args = parser.parse_args()
    files = settings_files(args.volume, json.loads(args.policy.read_bytes()))
    for path, data in files.items():
        _write(path, data)
    print("CTE2 server settings applied", len(files))


if __name__ == "__main__":
    main()

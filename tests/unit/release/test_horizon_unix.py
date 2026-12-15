"""Portable Horizon inputs and architecture boundaries."""

import io
import platform
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from scripts.release import build_vanilla_unix as builder


@pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine() != "arm64",
    reason="Check Apple's lipo on an Apple Silicon runner",
)
def test_native_staging_checks_macho_before_copying(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    program = Path(sys.executable)
    builder._stage_macos_program(program, runtime)
    assert (runtime / program.name).stat().st_mode & 0o111 == 0o111
    invalid = tmp_path / "horizon-client"
    invalid.write_bytes(b"not an executable")
    with pytest.raises(subprocess.CalledProcessError):
        builder._stage_macos_program(invalid, runtime)
    assert not (runtime / invalid.name).exists()


@pytest.mark.parametrize("linux", [False, True])
def test_shared_resources_do_not_ship_linux_binaries_on_mac(tmp_path, linux):
    archive = tmp_path / "payload.tar.gz"
    files = [
        "research-lock.json",
        "LICENSE",
        "LICENSES/engine.txt",
        "horizon-prepare",
        "horizon-client",
        "horizon-wasm-std.wasm",
        "exporters/common.jar",
        "lib/libasound.so.2",
        "mods/horizon/src/test/java/dev/horizonlab/parity/Export.java",
    ]
    with tarfile.open(archive, "w:gz") as payload:
        for name in files:
            entry = tarfile.TarInfo("horizon-linux-x86_64/" + name)
            entry.size = 3
            payload.addfile(entry, io.BytesIO(b"abc"))
    runtime = tmp_path / "horizon"
    builder._horizon_resources(archive, runtime, linux=linux)
    assert (runtime / "exporters/common.jar").read_bytes() == b"abc"
    assert (runtime / "horizon-prepare").is_file() == linux
    assert not (runtime / "horizon-client").exists()
    assert not (runtime / "lib").exists()


def test_mac_build_checks_pinned_source_before_extraction(tmp_path, monkeypatch):
    monkeypatch.setattr(builder.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(builder.platform, "machine", lambda: "arm64")
    source = tmp_path / "source.tar.gz"
    source.write_bytes(b"fixture")
    lock = {"assets": {"horizon-source.tar.gz": {"bytes": 7, "sha256": "0" * 64}}}
    with pytest.raises(ValueError, match="signed pin"):
        builder._horizon_macos(source, lock, tmp_path)

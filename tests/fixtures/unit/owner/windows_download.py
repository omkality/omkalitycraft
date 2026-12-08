"""Compile the real Windows wrapper with a controlled subprocess entrypoint."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def windows_download_check(tmp_path_factory):
    """Build the same C# implementation that runs from the Windows TUI."""
    compiler = (
        Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    if not compiler.is_file():
        pytest.skip(".NET Framework C# compiler unavailable")
    root = Path(__file__).resolve().parents[4]
    wrapper = Path(
        os.environ.get("OMK_TEST_OWNER_WRAPPER", root / "tui/windows/OwnerTerminal.cs")
    )
    output = tmp_path_factory.mktemp("owner-download") / "DownloadCheck.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:exe",
            "/main:DownloadCheck",
            "/reference:System.Windows.Forms.dll",
            f"/out:{output}",
            str(wrapper),
            str(Path(__file__).with_name("DownloadCheck.cs")),
        ],
        check=True,
        timeout=30,
    )
    return output

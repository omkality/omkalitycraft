import shutil
import subprocess
from pathlib import Path

import pytest


def test_persistent_dimensions_and_legacy_homes():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the KubeJS command fixture")
    root = Path(__file__).resolve().parents[3]
    script = (
        root
        / "profiles/pack-overlays/cte2-2.1.4/server/kubejs/server_scripts"
        / "omk-player-teleport.js"
    )
    subprocess.run(
        [node, root / "tests/fixtures/unit/game/cte2_teleport.cjs", script],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )

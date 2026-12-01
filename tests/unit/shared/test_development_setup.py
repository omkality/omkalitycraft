from pathlib import Path

import pytest

from api.settings.content import (
    get_instance_config,
    get_instance_manifest_settings,
    get_launch_profile,
    get_launcher_manifest_settings,
)
from omk.shared.profiles import load_profiles


def test_content_settings_survive_api_directory_move() -> None:
    assert get_instance_config("divinejourney2")
    assert get_launch_profile("divinejourney2")
    assert get_instance_manifest_settings("divinejourney2")
    assert get_launcher_manifest_settings()


def test_shipped_profile_catalog_lists_dj2_then_cte2() -> None:
    dj2, cte2 = load_profiles()
    assert dj2.id == "dj2"
    assert dj2.pack_version == "2.23.4"
    assert dj2.status == "ready"
    assert dj2.version_url.endswith(f"/releases/tag/{dj2.pack_version}")
    assert dj2.utilities_adapter == "ftbutilities_112"
    assert cte2.id == "cte2"
    assert cte2.pack_version == "2.1.4"
    assert cte2.minecraft == "1.20.1"
    assert cte2.utilities_adapter == "flan"


def test_duplicate_server_id_is_rejected(tmp_path: Path) -> None:
    entry = """
[[servers]]
id = "duplicate"
name = "Test"
minecraft = "1.12.2"
pack_version = "test"
loader = "forge"
utilities_adapter = "ftbutilities_112"
status = "testing"
"""
    path = tmp_path / "profiles.toml"
    path.write_text("schema_version = 1\n" + entry * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        load_profiles(path)

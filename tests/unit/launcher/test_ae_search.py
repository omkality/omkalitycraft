"""Keep DJ2's local AE2 search mode without trusting other config changes."""

import pytest

from launcher.releases import ReleaseError
from tests.fixtures.unit.launcher.install_case_paths import (
    CaseInstall,
    case_install,
    repository,
)

__all__ = ["case_install", "repository"]

CONFIG = "config/AppliedEnergistics2/AppliedEnergistics2.cfg"
TEMPLATE = (
    b"client {\n    S:SEARCH_MODE=AUTOSEARCH\n    S:TERMINAL_STYLE=TALL\n}\n"
    b"features {\n    I:limit=1\n}\n"
)
MANUAL = TEMPLATE.replace(b"AUTOSEARCH", b"MANUAL_SEARCH")


@pytest.mark.parametrize(("signed", "local"), [(b"\n", b"\r\n"), (b"\r\n", b"\n")])
def test_search_modes_and_forge_line_endings_need_no_download(
    case_install: CaseInstall, signed: bytes, local: bytes
) -> None:
    installer, generation = case_install
    with generation(CONFIG, TEMPLATE.replace(b"\n", signed), "1") as (
        release,
        requests,
    ):
        config = installer.install(release, lambda _: None) / CONFIG
        requests.clear()
        for mode in (
            b"AUTOSEARCH",
            b"AUTOSEARCH_KEEP",
            b"MANUAL_SEARCH",
            b"MANUAL_SEARCH_KEEP",
            b"JEI_AUTOSEARCH",
            b"JEI_AUTOSEARCH_KEEP",
            b"JEI_MANUAL_SEARCH",
            b"JEI_MANUAL_SEARCH_KEEP",
        ):
            expected = TEMPLATE.replace(b"AUTOSEARCH", mode)
            config.write_bytes(expected.replace(b"\n", local))
            assert installer.local_state("dj2")["state"] == "installed"
            installer.install(release, lambda _: None, clean_mods=True)
            assert requests == []
            assert config.read_bytes().replace(b"\r\n", b"\n") == expected


def test_repair_and_new_signed_default_keep_only_the_selected_mode(
    case_install: CaseInstall,
) -> None:
    installer, generation = case_install
    with generation(CONFIG, TEMPLATE, "1") as (release, requests):
        config = installer.install(release, lambda _: None) / CONFIG
        config.write_bytes(
            MANUAL.replace(b"TALL", b"SHORT").replace(b"limit=1", b"limit=9")
        )
        assert installer.local_state("dj2")["state"] == "incomplete"
        requests.clear()
        installer.install(release, lambda _: None)
        assert len(requests) == 1
        assert config.read_bytes() == MANUAL

    updated = TEMPLATE.replace(b"AUTOSEARCH", b"JEI_AUTOSEARCH").replace(
        b"limit=1", b"limit=2"
    )
    with generation(CONFIG, updated, "2") as (release, requests):
        installer.install(release, lambda _: None)
        assert config.read_bytes() == MANUAL.replace(b"limit=1", b"limit=2")
        assert installer.local_state("dj2")["state"] == "installed"
        requests.clear()
        installer.install(release, lambda _: None)
        assert requests == []


@pytest.mark.parametrize(
    "local",
    [
        MANUAL.replace(b"MANUAL_SEARCH", b"NOT_A_MODE"),
        MANUAL.replace(b"client {", b"features {"),
        MANUAL.replace(b"client {", b"client {\n    S:SEARCH_MODE=JEI_AUTOSEARCH"),
        MANUAL + b"client {\n    S:SEARCH_MODE=JEI_AUTOSEARCH\n}\n",
    ],
)
def test_invalid_or_ambiguous_search_mode_restores_signed_default(
    case_install: CaseInstall, local: bytes
) -> None:
    installer, generation = case_install
    with generation(CONFIG, TEMPLATE, "1") as (release, _):
        config = installer.install(release, lambda _: None) / CONFIG
        config.write_bytes(local)
        installer.install(release, lambda _: None)
        assert config.read_bytes() == TEMPLATE


@pytest.mark.parametrize(
    ("pack", "name"),
    [("cte2", CONFIG), ("dj2", "config/other/AppliedEnergistics2.cfg")],
)
def test_search_mode_exception_is_specific_to_dj2_and_exact_path(
    case_install: CaseInstall, pack: str, name: str
) -> None:
    installer, generation = case_install
    with generation(name, TEMPLATE, "1", pack_id=pack) as (release, _):
        config = installer.install(release, lambda _: None) / name
        config.write_bytes(MANUAL)
        assert installer.local_state(pack)["state"] == "incomplete"
        installer.install(release, lambda _: None)
        assert config.read_bytes() == TEMPLATE


def test_corrupt_download_cannot_overwrite_existing_search_mode(
    case_install: CaseInstall,
) -> None:
    installer, generation = case_install
    with generation(CONFIG, TEMPLATE, "1") as (release, _):
        config = installer.install(release, lambda _: None) / CONFIG
        config.write_bytes(MANUAL)

    updated = TEMPLATE.replace(b"limit=1", b"limit=2")
    with generation(CONFIG, updated, "2", served_payload=TEMPLATE) as (release, _):
        with pytest.raises(ReleaseError):
            installer.install(release, lambda _: None)
        assert config.read_bytes() == MANUAL

"""Readonly inventory shared by isolated project copies and candidate startup."""

from pathlib import PurePosixPath

from omk.backups.backup_store import _directory
from omk.backups.cold_backup_worker import digest
from omk.backups.offsite_process import OffsiteError
from omk.distribution import component_archive as archive

CANDIDATE_DIRECTORIES = (".omk/tmp", ".omk/java-home")


def _entries(game):
    _directory(game)
    files, dirs = set(), set()
    for path in game.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise OffsiteError("Linked project stage entry")
        name = path.relative_to(game).as_posix()
        (dirs if path.is_dir() else files).add(name)
    return files, dirs


def _directories(files, required_dirs):
    directories = set(required_dirs)
    for name in (*files, *required_dirs):
        directories.update(str(p) for p in PurePosixPath(name).parents if str(p) != ".")
    return directories


def _world_modes(game, world_files):
    if any((game / name).stat().st_mode & 0o777 != 0o600 for name in world_files):
        raise OffsiteError("Project world file lost its private mode")


def check_game_files(game, files, modes, world_files, settings, *, required_dirs=()):
    """Verify the exact layout, bytes and modes of a known game inventory."""
    expected = set(files) | set(world_files)
    found_files, found_dirs = _entries(game)
    if found_files != expected or found_dirs != _directories(expected, required_dirs):
        raise OffsiteError("Project stage layout differs from its plan")
    if (
        archive.inventory(game, files, settings["runtime_bytes"]) != files
        or archive.inventory(game, world_files, settings["world_bytes"]) != world_files
    ):
        raise OffsiteError("Project stage bytes differ from selected archives")
    if any(
        (game / name).stat().st_mode & 0o777 != mode for name, mode in modes.items()
    ):
        raise OffsiteError("Project runtime mode differs from its archive")
    _world_modes(game, world_files)


def verify_candidate(game, world, settings, *, runtime_sha256, world_sha256):
    """Match the closed candidate volume against the verified return inventories."""
    names, directories = _entries(game)
    if directories != _directories(names, CANDIDATE_DIRECTORIES):
        raise OffsiteError("Project candidate layout differs from its return")
    if game.stat().st_mode & 0o077 or any(
        (game / name).stat().st_mode & 0o777 != 0o700 for name in CANDIDATE_DIRECTORIES
    ):
        raise OffsiteError("Project candidate directories must be private")
    world_names = {name for name in names if name.startswith(world + "/")}
    if world + "/level.dat" not in world_names:
        raise OffsiteError("Project candidate is missing the selected world")
    runtime = archive.inventory(game, names - world_names, settings["runtime_bytes"])
    saved_world = archive.inventory(game, world_names, settings["world_bytes"])
    modes = {name: (game / name).stat().st_mode & 0o777 for name in runtime}
    if (
        digest({"files": runtime, "modes": modes}) != runtime_sha256
        or digest(saved_world) != world_sha256
    ):
        raise OffsiteError("Project candidate content differs from its return")
    _world_modes(game, saved_world)

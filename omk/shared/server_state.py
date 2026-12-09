"""The public status flag written by confirmed owner power operations."""

import re
from pathlib import Path

from omk.shared.fs import regular, resolved


def stopped_marker(root: Path, server: str) -> Path:
    """Resolve the public marker without taking a path from a player request."""
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", server)
        or not root.is_absolute()
        or resolved(root) != root
        or not root.is_dir()
    ):
        raise ValueError("Invalid public server state path")
    path = root / f"{server}.state"
    if path.is_symlink() or path.is_junction():
        raise ValueError("Linked public server state")
    return path


def deliberately_stopped(root: Path | None, server: str) -> bool:
    """Recognize only a complete owner-written stopped flag."""
    if root is None:
        return False
    try:
        path = stopped_marker(root, server)
        if not regular(path, root):
            return False
        with path.open("rb") as file:
            return file.read(16) == b"stopped\n"
    except OSError, ValueError:
        return False

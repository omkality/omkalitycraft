"""Verify the API image inputs against committed trees, independent of checkout."""

import re
import subprocess

import pytest

from scripts.ci.api_image import fingerprint

DOCKERFILE = "deploy/api/Dockerfile"
FILTER = DOCKERFILE + ".dockerignore"
RULES = """**
!pyproject.toml
!uv.lock
!api/**/*.py
!api/settings/manifest.json
!omk/shared/fs.py
"""


def test_fingerprint_tracks_only_committed_api_inputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        return subprocess.check_output(["git", *args], text=True, timeout=15).strip()

    def write(name, text):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(title, *options):
        identity = ["-c", "user.name=CI", "-c", "user.email=ci@example.invalid"]
        git(*identity, "commit", "--no-gpg-sign", "-qm", title, *options)

    git("init", "--quiet")
    inputs = {
        DOCKERFILE: "FROM scratch\nCOPY . /backend\n",
        FILTER: RULES,
        "pyproject.toml": "[project]\n",
        "uv.lock": "version = 1\n",
        "api/main.py": "app = 1\n",
        "api/routes/v1/items.py": "items = []\n",
        "api/settings/manifest.json": "{}\n",
        "omk/shared/fs.py": "mode = 1\n",
    }
    for name, body in inputs.items():
        write(name, body)
    git("add", ".")
    commit("base")
    for name in ("docs/guide.md", "omk/owner/status.py", "api/settings/other.json"):
        write(name, "ignored")
    git("add", ".")
    commit("unrelated")
    for name, body in inputs.items():
        write(name, body + "\n")
        commit(name, "-a")
    write("api/new.py", "value = 1\n")
    git("add", "api/new.py")
    commit("added")
    git("mv", "api/new.py", "api/renamed.py")
    commit("renamed")
    git("rm", "api/renamed.py")
    commit("deleted")
    git("update-index", "--chmod=+x", "api/main.py")
    commit("executable")
    write(FILTER, RULES + "!api/**/*.json\n")
    commit("unsupported", "-a")

    # Read older revisions while the checkout contains the unsupported rule.
    *revisions, invalid = git("rev-list", "--reverse", "HEAD").splitlines()
    base, unrelated, *changes, added, renamed, deleted, executable = map(
        fingerprint, revisions
    )
    assert re.fullmatch("[0-9a-f]{64}", base)
    assert unrelated == base
    previous = base
    for name, changed in zip(inputs, changes, strict=True):
        assert changed != previous, name
        previous = changed
    assert added != previous
    assert renamed != added
    assert deleted != renamed
    assert deleted == previous
    assert executable != deleted
    with pytest.raises(ValueError):
        fingerprint(invalid)

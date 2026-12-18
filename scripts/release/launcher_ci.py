"""Read-only rehearsal or preparation of an owner-tagged GitHub draft."""

import argparse
import base64
import json
import os
from pathlib import Path

from launcher.install import current_platform
from launcher.version import VERSION
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.candidate import Candidate, Policy
from scripts.release.check_macos import _revision
from scripts.release.launcher_github import assemble, draft, verify_ref
from scripts.release.launcher_native import build_native
from scripts.release.record_deployment import REPOSITORY, GitHub


def check_event(
    item: Candidate, event: str, ref: str, payload: dict, *, writing: bool
) -> None:
    """Fail closed on mismatched tags, deletions, branch builds or manual writes."""
    if (
        event == "workflow_dispatch"
        and not writing
        and ref in {"refs/heads/master", "refs/heads/dev"}
    ):
        return
    if (
        event != "push"
        or ref != "refs/tags/" + item.tag
        or not payload["created"]
        or payload["deleted"]
        or payload["forced"]
    ):
        raise ValueError(
            "Expected a newly created launcher tag, or a read-only rehearsal"
        )


def main() -> None:
    """Run one release job. Only the draft command needs a token with contents write."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("validate", "build", "verify", "draft"))
    args = parser.parse_args()
    commit, dirty = _revision()
    if (
        dirty
        or commit != os.environ["GITHUB_SHA"]
        or os.environ["GITHUB_REPOSITORY"] != REPOSITORY
    ):
        raise ValueError("Unexpected checkout")
    item = Candidate(
        VERSION, commit, Policy(**json.loads(os.environ["LAUNCHER_POLICY"]))
    )
    event = os.environ["GITHUB_EVENT_NAME"]
    check_event(
        item,
        event,
        os.environ["GITHUB_REF"],
        json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()),
        writing=args.step == "draft",
    )
    notes = item.notes((PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    folder = PROJECT_ROOT / ".local/candidates"
    if args.step in {"validate", "build"}:
        root = base64.b64decode(os.environ["LAUNCHER_ROOT_BASE64"], validate=True)
        item.policy.check_root(root)
        if args.step == "validate" and event == "push":
            verify_ref(GitHub(os.environ["GH_TOKEN"]), item)
        if args.step == "build":
            if os.environ["EXPECTED_PLATFORM"] != current_platform():
                raise ValueError("Wrong builder architecture")
            build_native(item, root, folder)
            if _revision() != (commit, False):
                raise ValueError("Source changed during packaging")
    else:
        assemble(item, folder)
        if args.step == "draft":
            print("Draft", draft(GitHub(os.environ["GH_TOKEN"]), item, folder))
        else:
            print(notes)
            print("Verified", item.tag, commit, len(list(folder.iterdir())), "assets")


if __name__ == "__main__":
    main()

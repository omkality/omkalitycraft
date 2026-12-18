"""Owner commands for the three-platform launcher release. No implicit publication."""

import argparse
import json
from pathlib import Path

from launcher.version import VERSION
from omk.shared.profiles import PROJECT_ROOT
from scripts.release.candidate import Candidate, Policy, verify_set
from scripts.release.check_macos import _revision
from scripts.release.launcher_channel import (
    _forward,
    accepted,
    baseline,
    sign,
    verify_signed,
)
from scripts.release.launcher_delivery import check_packs, finish, publish, switch
from scripts.release.launcher_github import assemble, fetch_assets
from scripts.release.launcher_native import accept
from scripts.release.record_deployment import GitHub, github_token, sha256
from scripts.release.stage_macos import fetch_public


def dry_run(item: Candidate, work: Path) -> None:
    """Read only local artifacts, including existing receipts and signatures if present."""
    digests = verify_set(item, work / "assets")
    print(item.tag, item.commit)
    for platform, digest in digests.items():
        print(platform, digest)
    if (work / "public").exists():
        previous = baseline(item, work / "public")
        if not item.preview:
            _forward(item, previous)
        print("Исходный timestamp", previous.stamp)
    else:
        print("Нет снимка канала. Проверены только файлы.")
    if (work / "receipts").exists() or (work / "signed").exists():
        accepted(item, work)
        print("Приёмка подтверждена для трёх платформ.")
    else:
        print("Ожидается приёмка владельцем.")
    if (work / "signed").exists():
        print("Проверен итоговый timestamp", verify_signed(item, work, digests).stamp)
    elif not item.preview:
        print("Подписанный комплект отсутствует. Публикация заблокирована.")


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--policy", type=Path, default=PROJECT_ROOT / ".local/policy.json"
    )
    parser.add_argument(
        "--work", type=Path, default=PROJECT_ROOT / ".local" / f"launcher-v{VERSION}"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser(
        "fetch", help="Fetch and verify GitHub assets and the public baseline"
    )
    actions.add_parser(
        "snapshot", help="Fetch a fresh baseline into a new public directory"
    )
    actions.add_parser(
        "assemble", help="Add aliases to the nine files from a manual rehearsal"
    )
    actions.add_parser("dry-run", aliases=["check"], help="Verify local inputs only")
    native = actions.add_parser(
        "accept",
        help="Confirm clean installation, game launch, upgrade and portable restart on this OS",
    )
    native.add_argument("--tested-sha256", type=sha256, required=True)
    for action in ("sign", "publish", "activate", "finish"):
        sub = actions.add_parser(action, allow_abbrev=False)
        sub.add_argument("--confirm", required=True, help="Exact launcher-v tag")
        if action == "sign":
            sub.add_argument("--keys-dir", type=Path, required=True)
        if action in {"publish", "activate"}:
            sub.add_argument(
                "--repository",
                type=Path,
                required=action == "activate",
                help="Existing origin updates directory",
            )
        if action == "finish":
            sub.add_argument("--confirmed-upgrades", action="store_true", required=True)
    return parser.parse_args()


def main() -> None:
    """Run only the selected phase. Signing and dry-run never obtain GitHub credentials."""
    args = _arguments()
    commit, dirty = _revision()
    if dirty:
        raise ValueError("Use a clean checkout of the exact reviewed revision")
    item = Candidate(VERSION, commit, Policy(**json.loads(args.policy.read_bytes())))
    item.notes((PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
    work = args.work
    if getattr(args, "confirm", item.tag) != item.tag:
        raise ValueError("Confirm the exact tag of this release")
    match args.action:
        case "fetch" | "snapshot":
            if args.action == "fetch":
                fetch_assets(GitHub(github_token()), item, work / "assets")
            check_packs(item)
            fetch_public(args.policy, work / "public")
            print("Исходный timestamp", baseline(item, work / "public").stamp)
        case "assemble":
            assemble(item, work / "assets")
        case "dry-run" | "check":
            dry_run(item, work)
        case "accept":
            accept(item, work / "assets", work / "receipts", args.tested_sha256)
        case "sign":
            if args.keys_dir.resolve().is_relative_to(work.resolve()):
                raise ValueError(
                    "Keep offline signing material outside the release workspace"
                )
            sign(item, work, args.keys_dir)
        case "publish":
            publish(GitHub(github_token()), item, work, args.repository)
        case "activate":
            switch(GitHub(""), item, work, args.repository)
        case "finish":
            print(
                "launcher-stable",
                finish(
                    GitHub(github_token()),
                    item,
                    work,
                    confirmed_upgrades=args.confirmed_upgrades,
                ),
            )


if __name__ == "__main__":
    main()

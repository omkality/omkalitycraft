"""Update CTE2 loading tips before signing a client pack."""

import argparse
import json
from pathlib import Path

from launcher.releases import inside

CLIENT_OVERLAY = (
    Path(__file__).resolve().parents[2] / "profiles/pack-overlays/cte2-2.1.4/client"
)
TIP_SETTINGS = "config/tips.json"
EXCLUDED_TIPS = ("tipsmod:cte2_akliz", "tipsmod:cte2_discord")


def apply(root: Path) -> tuple[str, ...]:
    """Apply the shared tip policy and return every modified pack path."""
    root = root.resolve(strict=True)
    settings_path = inside(root, TIP_SETTINGS)
    settings = json.loads(settings_path.read_bytes())
    ignored_tips = settings["ignoredTips"]
    if not isinstance(ignored_tips, list) or not all(
        isinstance(value, str) for value in ignored_tips
    ):
        raise ValueError("config/tips.json has an invalid ignoredTips list")
    settings["ignoredTips"] = list(dict.fromkeys([*ignored_tips, *EXCLUDED_TIPS]))
    settings["hideUnlocalizedTips"] = True

    changed = [TIP_SETTINGS]
    for source in sorted(CLIENT_OVERLAY.rglob("*.json")):
        path = source.relative_to(CLIENT_OVERLAY).as_posix()
        target = inside(root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        changed.append(path)
    settings_path.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return tuple(changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared_client", type=Path)
    apply(parser.parse_args().prepared_client)

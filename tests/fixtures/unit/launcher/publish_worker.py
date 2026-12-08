"""Publish a synthetic launcher from an independent interpreter."""

import os
import sys
import time
from pathlib import Path

from omk.distribution import updates


def main():
    mode, directory, platform = sys.argv[1:]
    folder = Path(directory)
    if mode == "concurrent":
        validate = updates._validate_version

        def wait_to_publish(*args):
            (folder / f"{platform}.entered").touch()
            deadline = time.monotonic() + 8
            while not (folder / "continue").exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError("Publisher test was not released")
                time.sleep(0.01)
            return validate(*args)

        updates._validate_version = wait_to_publish
    elif mode == "interrupt":
        replace = os.replace

        def stop_before_commit(source, target):
            if Path(target).name == "timestamp.json":
                os._exit(47)
            replace(source, target)

        os.replace = stop_before_commit

    (folder / f"{platform}.started").touch()
    updates.publish_update(
        folder / "cdn/updates",
        folder / "keys",
        folder / "bundle.zip",
        "1.1.0",
        "OmkalityCraft",
        platform=platform,
    )


if __name__ == "__main__":
    main()

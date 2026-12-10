import json
import threading

from launcher import horizon_inputs


def test_originals_continue_while_the_first_download_is_slow(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    metadata = tmp_path / "version.json"
    metadata.write_text(
        json.dumps(
            {
                "id": "test-version",
                "javaVersion": {"majorVersion": 25},
                "assetIndex": {
                    "id": "fixture",
                    "url": "https://piston-meta.mojang.com/index.json",
                    "size": 1,
                    "sha1": "a" * 40,
                },
            }
        ),
        encoding="utf-8",
    )
    jobs = tuple(
        horizon_inputs.Original(
            f"files/{number}",
            f"https://piston-data.mojang.com/{number}",
            1,
            "a" * 40,
        )
        for number in range(20)
    )
    last_started = threading.Event()

    def download(root, source, cancel, advance=None):
        if source.path == "assets/indexes/fixture.json":
            index = root / source.path
            index.parent.mkdir(parents=True)
            index.write_text('{"objects": {}}', encoding="utf-8")
        elif source == jobs[0]:
            assert last_started.wait(3), "Download queue blocked behind its first file"
        elif source == jobs[-1]:
            last_started.set()
        if advance is not None:
            advance(source.size, source.size)
        return source.size

    monkeypatch.setattr(horizon_inputs, "_jobs", lambda *_: jobs)
    monkeypatch.setattr(horizon_inputs, "_download", download)
    progress = []
    assert (
        horizon_inputs.originals(
            metadata,
            root,
            "test-version",
            threading.Event(),
            lambda *p: progress.append(p),
        )
        == root
    )
    assert progress[-1][:2] == (len(jobs), len(jobs))

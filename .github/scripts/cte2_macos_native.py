"""Verify that the complete Craft to Exile 2 profile creates an Apple Silicon game window."""

import base64
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from launcher.game import GameRunner
from launcher.install import Installer, ReleaseClient
from launcher.releases import read_release
from launcher.session import Session
from omk.distribution.publish import build_release
from scripts.release.build_cte2_unix_client import build

SIGNED_WINDOWS_MANIFEST = "e2390a80cd39d18c2f8bffdbb28e89b5dc577946be7adb8e2d0835eb0c771768"


class FixtureAuth(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.rstrip("/") == "/authlib-injector":
            raw = b'{"meta":{"serverName":"CTE2 client test","implementationName":"fixture","implementationVersion":"1"},"skinDomains":[]}'
            self.send_response(200)
        else:
            raw = b'{"error":"NotFound"}'
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *_):
        pass


assert sys.platform == "darwin" and platform.machine() == "arm64"
java_archive, trusted_keys = map(Path, sys.argv[1:])
root = Path(".local/cte2-macos-native").resolve()
root.mkdir(parents=True, exist_ok=False)
client = ReleaseClient("https://138.124.40.35", json.loads(trusted_keys.read_bytes()))
release = client.fetch("cte2", "windows-x64")
assert release.version == "2.1.4" and release.generation == 1
from urllib.request import urlopen
with urlopen("https://138.124.40.35/releases/cte2/windows-x64/manifest", timeout=15) as result:
    assert hashlib.sha256(result.read()).hexdigest() == SIGNED_WINDOWS_MANIFEST
installer = Installer(root / "source", client, workers=16)
# One CI runner reads immutable files. The player installer keeps its usual limit.
installer.workers = 16
last_report = 0

def progress(update):
    global last_report
    done = update.done
    if done >= last_report + 256 * 1024**2:
        last_report = done
        print("Verified installer bytes", done, flush=True)

with patch("launcher.install.current_platform", return_value="windows-x64"):
    source = installer.install(release, progress)
print("Verified exact Craft to Exile 2 source files", len(release.files), flush=True)

candidate = root / "native"
build(source, java_archive, candidate, root / "minecraft-cache", "macos-arm64")
portable = root / "portable"
game = portable / "instances/cte2"
game.parent.mkdir(parents=True)
shutil.move(candidate / "files", game)
key = Ed25519PrivateKey.generate()
public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
manifest = build_release(
    game, pack_id="cte2", version="2.1.4", minecraft="1.20.1", platform="macos-arm64",
    launch=json.loads((candidate / "launch.json").read_bytes()),
    key=key, minimum_launcher_version="0.3.8", generation=1,
)
native = read_release(json.dumps(manifest).encode(), {
    hashlib.sha256(public).hexdigest()[:16]: base64.b64encode(public).decode()
})
payload = manifest["manifest"]
staged_bytes = {
    "files": [(row["path"], row["size"], row["sha256"]) for row in payload["files"]],
    "launch": payload["launch"],
}
print("CTE2_MACOS_PROFILE_SHA256", hashlib.sha256(json.dumps(staged_bytes, sort_keys=True).encode()).hexdigest(), flush=True)
java = game / native.launch["java"]
assert subprocess.check_output(["lipo", "-archs", str(java)], text=True).strip() == "arm64"
subprocess.run([str(java), "-version"], check=True)

swift = root / "window.swift"
swift.write_text("""
import CoreGraphics
import Foundation
let pid = Int(CommandLine.arguments[1])!
let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
let windows = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] ?? []
let visible = windows.contains { item in
    guard item[kCGWindowOwnerPID as String] as? Int == pid,
          item[kCGWindowLayer as String] as? Int == 0,
          let bounds = item[kCGWindowBounds as String] as? [String: CGFloat]
    else { return false }
    return bounds["Width", default: 0] >= 400 && bounds["Height", default: 0] >= 300
}
exit(visible ? 0 : 1)
""", encoding="utf-8")
window = root / "visible-window"
subprocess.run(["xcrun", "swiftc", str(swift), "-o", str(window)], check=True)

with ThreadingHTTPServer(("127.0.0.1", 0), FixtureAuth) as auth:
    thread = threading.Thread(target=auth.serve_forever, daemon=True)
    thread.start()
    session = Session(
        f"http://127.0.0.1:{auth.server_port}", "CTE2MacSmoke",
        "782cc98f-2488-42b8-8e39-2fa21d9d97a6", "CTE2MacSmoke",
        "synthetic-cte2-test-access-token", "synthetic-cte2-test-client-token",
    )
    run = GameRunner(portable, memory_mb=5120).start(native, game, session)
    print("Started Apple Silicon Minecraft", run.process.pid, flush=True)
    try:
        deadline = time.monotonic() + 720
        while time.monotonic() < deadline and run.poll() is None:
            log = run.log_path.read_text(errors="replace") if run.log_path.exists() else ""
            if (
                "Backend library: LWJGL version 3.3.1" in log
                and "textures/atlas/blocks.png-atlas" in log
                and subprocess.run([str(window), str(run.process.pid)], check=False).returncode == 0
            ):
                print("CTE2_MACOS_ARM64_VISIBLE_GAME_WINDOW", len(native.files), flush=True)
                break
            time.sleep(3)
        else:
            if run.log_path.is_file():
                print(run.log_path.read_text(errors="replace")[-18000:])
            raise RuntimeError(f"Native CTE2 game window not confirmed, process code {run.poll()}")
    finally:
        if run.poll() is None:
            run.process.terminate()
            try:
                run.process.wait(20)
            except subprocess.TimeoutExpired:
                run.process.kill()
                run.process.wait(10)
        run.diagnostics_done.wait(10)
        auth.shutdown()

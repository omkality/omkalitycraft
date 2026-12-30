"""Check both production roles and run status against an isolated state marker."""

import json
import os
import re
from uuid import uuid4

from tests.fixtures.integration.api_compose_status import (
    ROOT,
    api_image,
    docker,
    request,
    wait_for,
)

__all__ = ["api_image"]
DEPLOY = ROOT / "deploy/api"


def test_api_serving_roles_share_only_the_reviewed_image(api_image, monkeypatch):
    root, image = api_image
    project = "omk-roles-" + uuid4().hex[:12]
    folder = root / project
    folder.mkdir()
    content, state, inbox = (folder / p for p in ("content", "state", "inbox"))
    for directory in (content, state, inbox):
        directory.mkdir()
    (state / "dj2.state").write_bytes(b"stopped\n")
    origin = "https://fixture.invalid"
    settings = {
        "OMK_API_CONTENT_SOURCE": content.as_posix(),
        "OMK_STATUS_STATE_SOURCE": state.as_posix(),
        "OMK_STATUS_NETWORK": project,
        "SERVER_STATUS_TARGETS": json.dumps({"dj2": {"host": "127.0.0.1", "port": 1}}),
        "HORIZON_AUTH_ORIGIN": origin,
        "OMK_CLIENT_REPORTS_SOURCE": inbox.as_posix(),
        "CLIENT_REPORTS_AUTH_URL": "http://127.0.0.1:18223",
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("OMK_REPORTS_API_IMAGE", "untrusted:latest")
    pin = docker(
        "compose", "-f", str(DEPLOY / "compose.ghcr.yaml"), "config", "--images"
    )
    assert re.fullmatch(r"ghcr\.io/omkality/omkalitycraft-api@sha256:[a-f0-9]{64}", pin)

    def compose(file):
        return ("compose", "-p", project, "-f", str(DEPLOY / f"compose.{file}.yaml"))

    for service, file in (("reports", "client-reports"), ("status", "status")):
        command = compose(file)
        model = json.loads(docker(*command, "config", "--format", "json"))
        assert set(model["services"]) == {service}
        role = model["services"][service]
        assert role["image"] == pin and "build" not in role
        assert role["platform"] == "linux/amd64" and role["read_only"]
        assert role["cap_drop"] == ["ALL"]
        mounts = {v["target"]: bool(v.get("read_only")) for v in role["volumes"]}
        if service == "reports":
            assert role["network_mode"] == "host"
            assert role["environment"]["API_HOST"] == "127.0.0.1"
            assert "SERVER_STATUS_TARGETS" not in role["environment"]
            assert mounts == {"/data/client-reports": False}
        else:
            assert role["ports"][0]["host_ip"] == "127.0.0.1"
            assert "CLIENT_REPORTS_ROOT" not in role["environment"]
            assert mounts == {"/data/content": True, "/data/server-state": True}

    override = folder / "fixture.yaml"
    override.write_text(
        f"services:\n  status:\n    image: {image}\n    restart: 'no'\n"
        "    ports: !override\n      - '127.0.0.1::8000'\n",
        encoding="utf-8",
    )
    status = (*compose("status"), "-f", str(override))
    subnet = os.environ.get("OMK_TEST_DOCKER_SUBNET")
    docker("network", "create", *(["--subnet", subnet] if subnet else []), project)
    try:
        docker(*status, "up", "-d", "--no-build", "--pull", "never")
        url = "http://" + docker(*status, "port", "status", "8000")
        wait_for(lambda: request(url, "/health"))
        snapshot = request(url, "/servers/status")
        assert snapshot["servers"]["dj2"]["state"] == "stopped"
        data = request(url, "/launcher/horizon/discovery")["discovery"]
        assert (
            data["session"]["endpoints"]["join"]["uri"]
            == origin + "/session/minecraft/join"
        )
    finally:
        docker(*status, "down", "--timeout", "5")
        docker("network", "rm", project)

"""Verify an isolated report inbox with the production Compose restrictions."""

import json
from uuid import uuid4

from tests.fixtures.integration.api_compose_status import ROOT, api_image, docker
from tests.fixtures.unit.launcher.client_incidents import report

__all__ = ["api_image"]

AUTH_PORT = 18223
REPORT_PORT = 18224
PLAYER = "e70f0218352540b9ad5822196993cd01"
TOKEN = "fixture-only-session-token"

AUTH = f"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class FixtureAuth(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/health':
            self.send_response(204)
            self.end_headers()
            return
        if self.path != '/minecraft/profile' or self.headers.get('Authorization') != 'Bearer {TOKEN}':
            return self.send_error(401)
        body = json.dumps({{'id': '{PLAYER}', 'name': 'FixturePlayer'}}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

HTTPServer(('127.0.0.1', {AUTH_PORT}), FixtureAuth).serve_forever()
"""


def test_report_compose_writes_only_its_private_volume(api_image):
    root, image = api_image
    project = "omk-reports-" + uuid4().hex[:12]
    directory = root / project
    directory.mkdir()
    volume = project + "-inbox"
    override = directory / "fixture.yaml"
    # Share a namespace with a synthetic issuer on Docker Desktop as well as Linux.
    # Neither the temporary issuer nor the report listener publishes a host port.
    override.write_text(
        "services:\n"
        "  reports:\n"
        "    restart: 'no'\n"
        "    network_mode: service:issuer\n"
        "    depends_on:\n"
        "      issuer:\n"
        "        condition: service_healthy\n"
        "    volumes: !override\n"
        "      - inbox:/data/client-reports\n"
        "  issuer:\n"
        f"    image: {image}\n"
        "    network_mode: none\n"
        "    healthcheck:\n"
        "      test: ['CMD', '.venv/bin/python', '-c', \"from urllib.request import urlopen; "
        f"urlopen('http://127.0.0.1:{AUTH_PORT}/health', timeout=1)\"]\n"
        "      interval: 1s\n"
        "      timeout: 2s\n"
        "      retries: 8\n"
        "    entrypoint:\n"
        "      - .venv/bin/python\n"
        "      - -c\n"
        "      - |\n"
        + "".join(f"        {line}\n" for line in AUTH.splitlines())
        + f"volumes:\n  inbox:\n    external: true\n    name: {volume}\n",
        encoding="utf-8",
    )
    env_file = directory / "fixture.env"
    env_file.write_text(
        f"OMK_REPORTS_API_IMAGE={image}\n"
        f"OMK_REPORTS_PORT={REPORT_PORT}\n"
        f"CLIENT_REPORTS_AUTH_URL=http://127.0.0.1:{AUTH_PORT}\n"
        f'OMK_CLIENT_REPORTS_SOURCE="{directory.as_posix()}"\n',
        encoding="utf-8",
    )
    compose = (
        "compose",
        "-p",
        project,
        "--env-file",
        str(env_file),
        "-f",
        str(ROOT / "deploy/api/compose.client-reports.yaml"),
        "-f",
        str(override),
    )
    docker("volume", "create", volume)
    try:
        docker(
            "run",
            "--rm",
            "--network",
            "none",
            "--user",
            "0:0",
            "-v",
            f"{volume}:/inbox",
            "--entrypoint",
            ".venv/bin/python",
            image,
            "-c",
            "import os; os.chown('/inbox', 10001, 10001); os.chmod('/inbox', 0o700)",
        )
        docker(*compose, "up", "-d", "--no-build", "--pull", "never")
        container = docker(*compose, "ps", "-q", "reports")
        payload = report(PLAYER)
        script = f"""
import json, os, sqlite3, time
from contextlib import closing
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

assert os.geteuid() == 10001
assert os.statvfs('/').f_flag & os.ST_RDONLY
request = Request(
    'http://127.0.0.1:{REPORT_PORT}/reports/client',
    data={json.dumps(payload).encode()!r},
    headers={{'Authorization': 'Bearer {TOKEN}', 'Content-Type': 'application/json'}},
)
for _ in range(100):
    try:
        with urlopen('http://127.0.0.1:{REPORT_PORT}/health', timeout=1) as response:
            assert response.status == 200
        break
    except URLError:
        time.sleep(0.1)
else:
    raise AssertionError('Report API health endpoint did not become ready')
try:
    with urlopen(request, timeout=5) as response:
        assert response.status == 201
        assert json.load(response)['id'] == {payload["id"]!r}
except HTTPError as error:
    raise AssertionError(f'Fixture POST failed: {{error.code}} {{error.read(512)!r}}') from None
with closing(sqlite3.connect('/data/client-reports/client-reports.sqlite3')) as db:
    assert db.execute('SELECT player FROM reports').fetchall() == [({PLAYER!r},)]
assert os.stat('/data/client-reports/client-reports.sqlite3').st_uid == 10001
"""
        docker("exec", container, ".venv/bin/python", "-c", script)
        docker(*compose, "stop", "-t", "10", "reports")
        finished = json.loads(docker("inspect", container))[0]["State"]
        assert finished["ExitCode"] == 0 and not finished["OOMKilled"]
    finally:
        docker(*compose, "down", check=False)
        docker("volume", "rm", volume, check=False)

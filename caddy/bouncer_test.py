#!/usr/bin/env python3
"""Checks the built image against a stand-in CrowdSec API.

What matters: Caddy starts and serves when the API can't be reached (the web
must not depend on it), banned visitors are refused, and what happens to known
bans when the API goes away.

    bouncer_test.py <image>
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BANNED, OTHER = "203.0.113.7", "203.0.113.8"
KEY = "test-key-not-secret"
requests_seen = []


class FakeApi(BaseHTTPRequestHandler):
    def do_GET(self):
        requests_seen.append((self.path, self.headers.get("X-Api-Key")))
        if not self.path.startswith("/v1/decisions/stream"):
            self.send_response(404)
            self.end_headers()
            return
        new = []
        if "startup=true" in self.path:
            new = [{"id": 1, "origin": "test", "type": "ban", "scope": "Ip", "value": BANNED,
                    "duration": "1h", "scenario": "test"}]
        body = json.dumps({"new": new, "deleted": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def annotate(level, message):
    """Shows the line on the workflow run's page, readable without its log."""
    if os.environ.get("GITHUB_ACTIONS"):
        text = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{level} title=bouncer test::{text}", flush=True)


def get(visitor, path="/"):
    request = urllib.request.Request("http://127.0.0.1:8080" + path,
                                     headers={"X-Forwarded-For": visitor})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return None


def wait_for(visitor, status, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        if get(visitor) == status:
            return True
        time.sleep(0.5)
    return False


def main(image):
    here = pathlib.Path(__file__).resolve().parent
    logs = tempfile.mkdtemp()
    os.chmod(logs, 0o777)
    template = (here / "bouncer-test.Caddyfile").read_text()
    assert template.count("api_url LAPI_URL") == 1
    results = []

    def check(label, passed):
        results.append(passed)
        print(("PASS " if passed else "FAIL ") + label, flush=True)
        if not passed:
            annotate("error", "FAIL " + label)

    def start(api_url):
        subprocess.run(["docker", "rm", "-f", "bouncer-test"], capture_output=True)
        config = pathlib.Path(tempfile.mkdtemp()) / "Caddyfile"
        config.write_text(template.replace("api_url LAPI_URL", f"api_url {api_url}"))
        config.parent.chmod(0o755)
        config.chmod(0o644)
        subprocess.run(
            ["docker", "run", "-d", "--name", "bouncer-test", "--network", "host",
             "-e", f"CROWDSEC_BOUNCER_KEY={KEY}",
             "-v", f"{config}:/etc/caddy/Caddyfile:ro",
             "-v", f"{logs}:/logs", image],
            check=True, capture_output=True)

    try:
        # Nothing listens on port 9: the API is unreachable from the start.
        start("http://127.0.0.1:9")
        check("starts and serves with the API unreachable", wait_for(OTHER, 200))

        api = ThreadingHTTPServer(("127.0.0.1", 8099), FakeApi)
        threading.Thread(target=api.serve_forever, daemon=True).start()
        start("http://127.0.0.1:8099")
        check("refuses a banned visitor", wait_for(BANNED, 403))
        check("serves another visitor", get(OTHER) == 200)
        check("sends the key from the environment",
              any(key == KEY for _, key in requests_seen))

        get(OTHER, "/x?api_key=SECRET1&ApiKey=SECRET2&keep=yes")
        time.sleep(1)
        log = subprocess.run(["docker", "exec", "bouncer-test", "cat", "/logs/access.log"],
                             capture_output=True, text=True).stdout
        check("access log hides API keys in addresses and keeps the rest",
              "keep=yes" in log and "REDACTED" in log
              and "SECRET1" not in log and "SECRET2" not in log)
        check("access log records the visitor's address", f'"client_ip":"{OTHER}"' in log)

        api.shutdown()
        api.server_close()
        time.sleep(5)
        check("keeps serving after the API goes away", get(OTHER) == 200)
        status = get(BANNED)
        print(f"INFO banned visitor after the API went away: HTTP {status}")
        annotate("notice", f"banned visitor after the API went away: HTTP {status}")
        check("still answers that visitor either way", status in (200, 403))
    finally:
        output = subprocess.run(["docker", "logs", "bouncer-test"], capture_output=True, text=True)
        if not results or not all(results):
            print(output.stderr[-4000:])
            # Test settings only: there is nothing secret in this output.
            annotate("error", "Caddy said:\n" + output.stderr[-3000:])
        subprocess.run(["docker", "rm", "-f", "bouncer-test"], capture_output=True)
    annotate("notice", f"{sum(results)} of {len(results)} checks passed")
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

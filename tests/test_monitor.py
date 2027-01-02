"""The health monitor's own shell script, run against a local server."""

import http.server
import json
import shutil
import subprocess
import textwrap
import threading
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).parent.parent / ".github" / "workflows" / "monitor.yml"
PRODUCTION = "https://backtrace-production.up.railway.app"


def _answer(code, status):
    return code, json.dumps({"status": status, "checks": [{"name": "scheduler", "status": status, "detail": "-"}]})


OK, WARNING, FAILING = _answer(200, "ok"), _answer(200, "warning"), _answer(503, "failing")
PLATFORM_DOWN = 502, json.dumps({"status": "error", "message": "Application failed to respond"})


@pytest.mark.skipif(not (shutil.which("jq") and shutil.which("curl")), reason="needs jq and curl")
@pytest.mark.parametrize("answers, passes", [
    ([OK], True), ([WARNING], False), ([FAILING], False), ([PLATFORM_DOWN, OK], True), ([PLATFORM_DOWN], False)])
def test_the_monitor_passes_only_when_the_service_is_ok(tmp_path, answers, passes):
    left = list(answers)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            code, body = left.pop(0) if len(left) > 1 else left[0]
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    script = textwrap.dedent(WORKFLOW.read_text().split("run: |\n")[1])
    assert script.count(PRODUCTION) == 1
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        # The pauses between retries are curl's own; --retry-delay shortens them for the test.
        script = script.replace(PRODUCTION, f"--retry-delay 1 http://127.0.0.1:{server.server_port}")
        result = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=60)
        server.shutdown()
    assert (result.returncode == 0) is passes, result.stdout + result.stderr

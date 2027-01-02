"""start.sh restarts a scheduler that stops, and starts the API without the broker keys."""

import os
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_scheduler_is_restarted_and_the_api_gets_no_keys(tmp_path):
    for name, body in {
        "python": f'echo "$ALPACA_API_KEY" >> {tmp_path}/scheduler.txt; exit 1',
        "uvicorn": f'echo "[$ALPACA_API_KEY$ALPACA_SECRET_KEY] $* $STARTED_BY" > {tmp_path}/api.txt; exec sleep 30',
    }.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "PORT": "1234", "SCHEDULER_RESTART_SECONDS": "0.05",
           "ALPACA_API_KEY": "key", "ALPACA_SECRET_KEY": "secret"}
    started = subprocess.Popen(["sh", "start.sh"], cwd=ROOT, env=env, start_new_session=True,
                               stdout=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 10
        scheduler, api = tmp_path / "scheduler.txt", tmp_path / "api.txt"
        while time.monotonic() < deadline:
            if api.exists() and api.read_text() and scheduler.exists() and scheduler.read_text().count("key") >= 3:
                break
            time.sleep(0.02)
        assert scheduler.read_text().count("key") >= 3, "started, stopped, and started again"
        assert api.read_text().startswith("[] live.api:app"), api.read_text()
        assert "--port 1234" in api.read_text() and api.read_text().strip().endswith("start.sh")
    finally:
        os.killpg(started.pid, signal.SIGKILL)
        started.wait()

#!/bin/sh
# What production runs: the scheduler, restarted if it stops, and the API.
#
# The API is started without the broker keys. It does not use them, so it should not have
# them. It is the container's main process: if it stops, the platform restarts both.

(
  while true; do
    python -m live.scheduler
    echo "{\"level\": \"error\", \"logger\": \"start\", \"message\": \"The scheduler stopped with code $?. Restarting it.\"}"
    sleep "${SCHEDULER_RESTART_SECONDS:-30}"
  done
) &

# STARTED_BY is how scripts/verify_production.py can tell that the host really runs this file.
exec env -u ALPACA_API_KEY -u ALPACA_SECRET_KEY STARTED_BY=start.sh \
  uvicorn live.api:app --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log

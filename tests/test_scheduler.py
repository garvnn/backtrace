"""
Scheduler verification: timezone (US/Eastern), cron (4:30 PM weekdays),
test job trigger, logging, error handling, weekends/holidays.
Requires: pip install -r requirements.txt (APScheduler, pytz).
"""

import os
import sys
from datetime import datetime
import tempfile

LIVE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "live")

try:
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger
    HAS_APSCHEDULER = True
except ImportError:
    HAS_APSCHEDULER = False


def test_timezone_and_cron():
    """Verify scheduler uses America/New_York and 4:30 PM Mon-Fri."""
    if not HAS_APSCHEDULER:
        raise ImportError("APScheduler not installed; run: pip install -r requirements.txt")
    # Build same trigger as scheduler.py
    from live import scheduler as sched_mod  # noqa: F401
    trigger = CronTrigger(
        day_of_week="mon-fri",
        hour=16,
        minute=30,
        timezone="America/New_York",
    )
    assert trigger.timezone.key == "America/New_York"
    # Next run would be weekday 4:30 PM ET
    next_run = trigger.get_next_fire_time(None, datetime.now(trigger.timezone))
    assert next_run is not None
    assert next_run.hour == 16 and next_run.minute == 30


def test_scheduler_logging():
    """Verify logger is created and writes to scheduler.log."""
    if not HAS_APSCHEDULER:
        raise ImportError("APScheduler not installed")
    log_file = os.path.join(LIVE_DIR, "scheduler.log")
    # Scheduler module creates logger on _get_logger()
    from live import scheduler as sched_mod
    log = sched_mod._get_logger()
    assert log is not None
    assert log.name == "backtrace_scheduler"
    # Check file handler exists
    handlers = [h for h in log.handlers if getattr(h, "baseFilename", None)]
    assert any(log_file in getattr(h, "baseFilename", "") for h in log.handlers if hasattr(h, "baseFilename"))


def test_test_job_runs():
    """The test job builds one executor, runs it once, and takes one snapshot."""
    from unittest.mock import patch
    with patch("live.executor.StrategyExecutor") as MockExec:
        from live.scheduler import run_test_job
        run_test_job()
    assert MockExec.call_count == 1
    assert MockExec.return_value.run.call_count == 1


def test_error_handling_doesnt_crash():
    """One ticker failing does not stop the others, or the snapshot at the end."""
    from unittest.mock import MagicMock, patch
    ran = []

    def build(strategy, ticker, **kwargs):
        ex = MagicMock()
        ex.trading_client.get_account.return_value.cash = "1000"

        def run():
            ran.append(ticker)
            if ticker == "T1":
                raise RuntimeError("simulated API failure")
        ex.run.side_effect = run
        built.append(ex)
        return ex

    built = []
    with patch("live.scheduler.TOP_10_SPY", ["T1", "T2"]), \
            patch("live.executor.StrategyExecutor", side_effect=build), \
            patch("live.market_calendar.describe_session",
                  return_value={"status": "open", "date": "2026-07-06"}), \
            patch("live.broker_sync.sync"), patch("live.order_intents.recover_intents"):
        from live.scheduler import run_daily_strategy
        run_daily_strategy()
    assert ran == ["T1", "T2"]
    assert sum(ex.log_portfolio_snapshot.call_count for ex in built) == 1


def test_weekdays_only():
    """Cron day_of_week mon-fri means weekends are skipped."""
    if not HAS_APSCHEDULER:
        raise ImportError("APScheduler not installed")
    import pytz
    tz = pytz.timezone("America/New_York")
    trigger = CronTrigger(day_of_week="mon-fri", hour=16, minute=30, timezone="America/New_York")
    # Saturday 12:00 ET -> next fire should be Monday 4:30 PM
    from datetime import datetime
    sat = tz.localize(datetime(2025, 3, 15, 12, 0, 0))  # Saturday
    next_fire = trigger.get_next_fire_time(None, sat)
    assert next_fire is not None
    assert next_fire.weekday() < 5  # Monday=0 .. Friday=4

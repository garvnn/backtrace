"""
Runs the strategy once after every session, and keeps a record of whether it did.

    python -m live.scheduler          # run until stopped: weekdays at 16:30 New York
    python -m live.scheduler --once   # one run now, then exit

Momentum only, on the ten tickers below. Orders are DAY market orders placed after the
close, so they fill at the next open. Every run, including one that failed or never
happened, leaves a row in scheduler_runs; live/health.py judges the service from those.
"""

import argparse
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from analytics.reconciliation import parse_ts
from live import heartbeat
from live import log as logs
from live.alpaca_retry import with_retry, with_timeout
from live.database import Database
from live.health import NEW_YORK, covers_session, due_at
from live.settings import DB_PATH, catch_up_enabled

log = logging.getLogger("live.scheduler")

# Ticker universe (top 10 SPY holdings by weight)
TOP_10_SPY = [
    "AAPL",
    "MSFT",
    "NVDA",
    "GOOGL",
    "AMZN",
    "META",
    "TSLA",
    "BRK.B",
    "UNH",
    "XOM",
]

#: A late run still decides on today's close and fills at the next open, so it may start
#: late. APScheduler's default is one second, after which it silently skips the run.
MISFIRE_GRACE_SECONDS = 3600
#: After this, a run that has not started is not going to.
TOO_LATE = timedelta(seconds=MISFIRE_GRACE_SECONDS + 300)


def today_in_new_york():
    return datetime.now(NEW_YORK).date()


def cash_to_spend(client, db):
    """
    Account cash, less what buys still waiting to fill will use.

    Cash only falls when an order fills, so a second run the same evening would otherwise
    spend it twice. A market order has no price; the one it was decided on is used, or
    the most a position may cost if that was not recorded.
    """
    from alpaca.trading.enums import OrderSide, QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    from trading_constants import MAX_DOLLAR_PER_STOCK

    cash = float(with_retry(client.get_account, description="get_account").cash)
    queued = with_retry(lambda: client.get_orders(GetOrdersRequest(
        status=QueryOrderStatus.OPEN, side=OrderSide.BUY, limit=500)), description="get_orders(open buys)")
    decided = {t["order_id"]: t["price"] for t in db.get_all_trades()}
    for order in queued:
        price = decided.get(str(order.id))
        cash -= float(order.qty) * price if price else MAX_DOLLAR_PER_STOCK
    return max(0.0, cash)


def run_daily_strategy(trigger="scheduled"):
    """
    One run, recorded from start to finish. Returns its status.

    A step that fails is written down and the run goes on, except that a ticker whose own
    step failed is not traded. A crash leaves the row as 'running'; the next start of the
    scheduler marks it failed.
    """
    db = Database(DB_PATH)
    day = today_in_new_york()
    run_id = db.start_run(day, trigger)
    log.info("Run started", extra={"run": run_id, "session": str(day), "trigger": trigger})
    problems = []
    try:
        status = _run(db, day, problems)
    except Exception as exc:
        log.exception("Run failed")
        status = "failed"
        problems.append(f"{type(exc).__name__}: {exc}")
    db.finish_run(run_id, status, problems)
    (log.info if status in ("completed", "market_closed") else log.error)(
        "Run finished: %s", status, extra={"run": run_id, "problems": problems})
    return status


def _run(db, day, problems):
    from live.account_check import check_account
    from live.broker_sync import sync
    from live.executor import StrategyExecutor
    from live.market_calendar import UNKNOWN, describe_session
    from live.order_intents import recover_intents
    from strategies.momentum import MomentumStrategy
    from trading.sizing import SessionBudget
    from trading_constants import CAPITAL_FRACTION

    def problem(what, exc):
        log.error("%s: %s", what, exc, exc_info=exc)
        problems.append(f"{what}: {exc}")

    def executor(ticker, **kw):
        strategy = MomentumStrategy()
        return StrategyExecutor(strategy, ticker=ticker, params={"lookback_period": strategy.lookback_period}, **kw)

    account = executor(TOP_10_SPY[0])
    client = account.trading_client

    # The timer fires on weekdays, which includes holidays. An unreadable calendar does
    # not stop the run: not trading because a metadata call failed would be its own fault.
    session = describe_session(client, day)
    if session["status"] == "closed":
        return "market_closed"
    if session["status"] == UNKNOWN:
        problem("Market calendar unreadable, ran anyway", session.get("error"))

    # Settle what the last run left open, then bring the record in step with the broker.
    # Recovery goes first, so that a lost order gets its original decision back.
    try:
        recover_intents(db, client, log=log.warning)
        sync(db.db_path, client, log=log.info)
    except Exception as exc:
        problem("Broker sync failed", exc)

    # One ceiling for all ten tickers, so that together they cannot spend more than the cash.
    budget = None
    for ticker in TOP_10_SPY:
        try:
            if budget is None:
                budget = SessionBudget(cash_to_spend(client, db) * CAPITAL_FRACTION)
                log.info("Budget for this run: $%.2f", budget.remaining)
            executor(ticker, session_budget=budget).run()
        except Exception as exc:
            problem(f"{ticker} not traded", exc)

    # One snapshot for the account, after every ticker.
    try:
        verdict = account.log_portfolio_snapshot()
        if verdict is None:
            problems.append("Snapshot refused: the account reading contradicted itself or the record")
    except Exception as exc:
        problem("Snapshot failed", exc)

    # Again, because the orders just placed are not in the copy of the broker's records yet.
    try:
        sync(db.db_path, client, log=log.info)
        report, found = check_account(db)
        if report:
            db.set_status("reconciliation", report)
        problems += [f"Account check: {p}" for p in found]
    except Exception as exc:
        problem("Account check failed", exc)
    return "completed_with_problems" if problems else "completed"


def _explain_no_run(db, client, day):
    """Write the row for a weekday that has none."""
    from live.market_calendar import get_session

    if not get_session(client, day):
        db.record_session(day, "market_closed")
    elif db.ran_between(due_at(day), due_at(day + timedelta(days=1))):
        # A rollback: the version before this one traded, and kept no list of runs.
        db.record_session(day, "completed", "Run by an older version, which did not record problems.")
    else:
        log.error("No run for %s", day)
        db.record_session(day, "missed", "No decision or snapshot was recorded.")


def note_missed_runs(db, client, now=None, grace=timedelta(0)):
    """
    Write a row for every weekday that should have had a run and has none, saying why.

    grace is how long after 16:30 a run may still start. Nothing is written until then.

    Returns today's date if CATCH_UP_MISSED_RUN is set and today's run is missing, or was
    cut short, and can still be made up. That is tried once.
    """
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(NEW_YORK).date()
    first_seen = parse_ts(db.get_status("scheduler")["payload"]["first_seen"])
    runs = db.get_runs(100)
    covered = {r["session_date"] for r in runs if covers_session(r)}
    day = max(first_seen.astimezone(NEW_YORK).date(), today - timedelta(days=30))
    while day <= today:
        if first_seen < due_at(day) < now - grace and day.weekday() < 5 and day.isoformat() not in covered:
            _explain_no_run(db, client, day)
        day += timedelta(days=1)

    mine = [r for r in db.get_runs(100) if r["session_date"] == today.isoformat() and covers_session(r)]
    unfinished = bool(mine) and mine[0]["status"] in ("missed", "failed")
    tried = any(r["trigger"] == "catch_up" for r in mine)
    return today if catch_up_enabled() and unfinished and not tried else None


def start_up(db, client):
    """Before the timer starts: own up to what went wrong while this was not running."""
    interrupted = db.fail_interrupted_runs()
    if interrupted:
        log.error("%d run(s) were cut short when the scheduler last stopped", interrupted)
    heartbeat.beat(client, db)
    try:
        late = note_missed_runs(db, client)
    except Exception as exc:  # the calendar is unreadable; health.py still sees the gap
        log.error("Could not check for missed runs: %s", exc)
        return
    if late:
        log.warning("Making up today's missed run")
        run_daily_strategy("catch_up")


def report(client, db):
    """Every few minutes: that this is alive, what the account holds, and any run that never started."""
    heartbeat.beat(client, db)
    try:
        note_missed_runs(db, client, grace=TOO_LATE)
    except Exception as exc:
        log.warning("Could not check for missed runs: %s", exc)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--once", action="store_true", help="run now and exit; places paper orders")
    args = p.parse_args()
    logs.configure()
    from alpaca.trading.client import TradingClient

    from live.settings import alpaca_keys
    db, client = Database(DB_PATH), with_timeout(TradingClient(*alpaca_keys(), paper=True))
    if args.once:
        if client.get_clock().is_open:
            raise SystemExit("The market is open. A run now would decide on half a day's prices and fill "
                             "the same day, which the backtest cannot reproduce. Wait for the close.")
        raise SystemExit(0 if run_daily_strategy("manual") in ("completed", "market_closed") else 1)
    start_up(db, client)
    scheduler = BlockingScheduler(timezone=NEW_YORK)
    scheduler.add_job(
        run_daily_strategy, CronTrigger(day_of_week="mon-fri", hour=16, minute=30,
                                        timezone=NEW_YORK),
        id="daily_run", misfire_grace_time=MISFIRE_GRACE_SECONDS, coalesce=True, max_instances=1)
    scheduler.add_job(report, IntervalTrigger(minutes=heartbeat.EVERY_MINUTES), args=(client, db),
                      id="heartbeat", misfire_grace_time=None, coalesce=True, max_instances=1)
    log.info("Scheduler started: weekdays at 16:30 New York")
    scheduler.start()


if __name__ == "__main__":
    main()

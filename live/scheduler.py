"""
Daily strategy executor - runs at market close (4:30 PM ET) on weekdays.

Runs Momentum on each of the top 10 SPY tickers. Stat Arb is not run live; it remains
available for backtesting only. See run_daily_strategy for why there is no longer a
per-ticker strategy choice.
Logs to scheduler.log and console. Errors for one ticker do not stop the rest.

Usage:
  From project root:  python -m live.scheduler
  From live/:         python scheduler.py
Keeps running until interrupted (Ctrl+C). For background: nohup python -m live.scheduler & or use screen/tmux.
"""

import os
import logging
import traceback
from datetime import datetime, timedelta

LIVE_DIR = os.path.dirname(os.path.abspath(__file__))

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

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

# Logging: file + console
LOG_FILE = os.path.join(LIVE_DIR, "scheduler.log")
_logger = None


def _get_logger():
    global _logger
    if _logger is not None:
        return _logger
    logger = logging.getLogger("backtrace_scheduler")
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    fh = logging.FileHandler(LOG_FILE)
    fh.setFormatter(formatter)
    logger.addHandler(fh)
    ch = logging.StreamHandler()
    ch.setFormatter(formatter)
    logger.addHandler(ch)
    _logger = logger
    return logger


def _calendar_probe(strategy_cls, executor_cls):
    """
    A trading client to ask about the calendar, before any ticker work starts.

    Constructing an executor is how this module gets an authenticated client;
    the ticker it is given is irrelevant to a calendar lookup.
    """
    return executor_cls(strategy_cls(), ticker=TOP_10_SPY[0]).trading_client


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

    cash = float(client.get_account().cash)
    decided = {t["order_id"]: t["price"] for t in db.get_all_trades()}
    for order in client.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN, side=OrderSide.BUY)):
        price = decided.get(str(order.id))
        cash -= float(order.qty) * price if price else MAX_DOLLAR_PER_STOCK
    return max(0.0, cash)


def run_daily_strategy():
    """
    Run Momentum on every ticker in the universe. Stat Arb is not run live.

    Previously this asked strategy_selector.select_strategy_for_ticker to pick
    Momentum vs MA Crossover per ticker. That selector could not work: it fit on
    a 60-bar window split 70/30, giving 42 training rows, while Momentum needs a
    120-bar lookback and MA Crossover a 200-bar one. Both therefore produced
    all-zero signals, both profit probabilities came out exactly 0.00, the
    tie-break compared 0.0 to 0.0, and Momentum won by default - every ticker,
    every day. Production confirms it: 1,144 snapshots across 115 trading days
    are all tagged Momentum, and every log line reads
    "train prob M=0.00 MA=0.00; val prob M=0.00 MA=0.00".

    Removed rather than repaired. A meta-selector is a real idea, but it needs
    enough history to fit on and an out-of-sample test that can fail; adding one
    back is a deliberate piece of work, not a bug fix. Running one strategy
    honestly beats advertising a choice that never happened.
    """
    from strategies.momentum import MomentumStrategy
    from live.executor import StrategyExecutor
    from live.market_calendar import UNKNOWN, describe_session
    from trading.sizing import SessionBudget
    from trading_constants import CAPITAL_FRACTION

    log = _get_logger()
    log.info("Daily BackTrace job started")

    # Is today actually a session? The cron is Mon-Fri, which includes
    # Thanksgiving, July 4th and Christmas. On those days the run used to
    # proceed normally - stale bars, a signal off them, orders queued to the
    # next real session - and was saved from placing duplicates only by the
    # idempotency check, which is a different mechanism doing this one's job.
    #
    # An unreadable calendar does not stop the run. Refusing to trade because a
    # metadata endpoint is down would be its own failure; it is logged as
    # unknown and recorded on the run.
    session = None
    try:
        session = describe_session(_calendar_probe(MomentumStrategy, StrategyExecutor))
        if session["status"] == "closed":
            log.info("Market closed today (%s) - no trading, no snapshot", session["date"])
            log.info("Daily BackTrace job finished")
            return
        if session["status"] == UNKNOWN:
            log.warning("Could not read market calendar (%s); proceeding", session.get("error"))
        else:
            log.info(
                "Session %s open %s close %s%s",
                session["date"], session.get("session_open"), session.get("session_close"),
                " (half day)" if session.get("is_half_day") else "",
            )
    except Exception as cal_err:
        log.warning("Market calendar check failed (%s); proceeding", cal_err)

    # Shared across every ticker in this run: caps total new-BUY dollars at
    # actual account cash, not the (possibly margin-leveraged) buying_power
    # each ticker would otherwise see independently. Seeded lazily from the
    # first ticker that gets far enough to have a live trading_client.
    session_budget = None

    # Kept so the run can take exactly one account-level snapshot at the end.
    last_executor = None

    # Bring the database in step with the broker before placing new orders: settle
    # the previous run's fills (a DAY order placed at 16:30 fills at the next
    # open, ~17 hours later, so there is nothing to poll at submit time), mirror
    # every order, execution, dividend and fee, and fill any gaps in the record.
    # See live/broker_sync.py. It only fills empty fields and adds rows.
    try:
        from live.broker_sync import sync
        from live.order_intents import recover_intents
        probe = StrategyExecutor(MomentumStrategy(), ticker=TOP_10_SPY[0])
        # First, so an order the last run lost gets its original decision back.
        recover_intents(probe.db, probe.trading_client, log=log.warning)
        sync(probe.db.db_path, probe.trading_client, log=log.info)
    except Exception as sync_err:
        log.error("Broker sync failed (continuing to trade): %s", sync_err)

    for ticker in TOP_10_SPY:
        try:
            if session_budget is None:
                probe = StrategyExecutor(MomentumStrategy(), ticker=ticker)
                try:
                    cash = cash_to_spend(probe.trading_client, probe.db)
                    session_budget = SessionBudget(cash * CAPITAL_FRACTION)
                    log.info("Session capital budget for this run: $%.2f (from uncommitted cash $%.2f)", session_budget.remaining, cash)
                except Exception as budget_err:
                    log.warning("Could not determine account cash for session budget cap; proceeding without a batch-level cap: %s", budget_err)

            strategy = MomentumStrategy()
            params = {"lookback_period": strategy.lookback_period}
            executor = StrategyExecutor(strategy, ticker=ticker, params=params, session_budget=session_budget)
            executor.run()
            last_executor = executor
            log.info("Completed %s on %s", strategy.name, ticker)
        except Exception as e:
            log.error(
                "Failed %s: %s\n%s",
                ticker,
                e,
                traceback.format_exc(),
            )

    # One snapshot for the whole run, after every ticker has been processed.
    # A snapshot is account-level state, so taking it inside executor.run() wrote
    # one row per ticker - ten near-identical rows per trading day, which made
    # the equity curve's "daily" returns actually intra-run returns.
    if last_executor is not None:
        try:
            last_executor.log_portfolio_snapshot()
            log.info("Recorded end-of-run portfolio snapshot")
        except Exception as snap_err:
            log.error("Failed to record end-of-run snapshot: %s", snap_err)
    else:
        log.warning("No ticker completed; no snapshot recorded")

    log.info("Daily BackTrace job finished")


def run_test_job():
    """One-off test: run Momentum on AAPL to verify executor and logging."""
    from strategies.momentum import MomentumStrategy
    from live.executor import StrategyExecutor

    log = _get_logger()
    log.info("Test job started (Momentum on AAPL)")
    try:
        strategy = MomentumStrategy()
        executor = StrategyExecutor(strategy, ticker="AAPL")
        executor.run()
        executor.log_portfolio_snapshot()
        log.info("Test job completed successfully")
    except Exception as e:
        log.error("Test job failed: %s\n%s", e, traceback.format_exc())


if __name__ == "__main__":
    _get_logger()
    scheduler = BlockingScheduler()

    # 4:30 PM Eastern, Monday–Friday (after US market close)
    scheduler.add_job(
        run_daily_strategy,
        CronTrigger(
            day_of_week="mon-fri",
            hour=16,
            minute=30,
            timezone="America/New_York",
        ),
        id="daily_backtrace",
    )

    # Optional: uncomment to test scheduler without waiting for 4:30 PM (runs once in 1 min)
    # scheduler.add_job(
    #     run_test_job,
    #     "date",
    #     run_date=datetime.now() + timedelta(minutes=1),
    #     id="test_job",
    # )

    print(
        "BackTrace Live scheduler started. Runs daily at 4:30 PM ET (Mon–Fri). Ctrl+C to stop."
    )
    print(f"Logs: {LOG_FILE}")
    scheduler.start()

"""
The daily run end to end against a fake broker, and what is recorded when it goes wrong.
"""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

from live import heartbeat, scheduler
from live.database import Database
from live.migrations import connect
from tests.fake_broker import FakeBroker, api_error

NY = ZoneInfo("America/New_York")


@pytest.fixture
def service(tmp_path, monkeypatch):
    """(db, broker) with every executor wired to them and a rising price for each ticker."""
    db, broker = Database(str(tmp_path / "service.db")), FakeBroker()
    bars = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "volume": 1e6,
                         "close": [50 + i * 0.25 for i in range(200)] + [100.0]},
                        index=pd.date_range("2026-01-01", periods=201, freq="B", name="timestamp"))
    data = SimpleNamespace(_session=requests.Session(), get_stock_bars=lambda request: SimpleNamespace(df=bars))
    monkeypatch.setenv("ALPACA_API_KEY", "test")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test")
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr("live.executor.TradingClient", lambda *a, **k: broker)
    monkeypatch.setattr("live.executor.StockHistoricalDataClient", lambda *a, **k: data)
    monkeypatch.setattr("live.executor.DB_PATH", db.db_path)
    monkeypatch.setattr(scheduler, "DB_PATH", db.db_path)
    return db, broker


def test_a_clean_run_trades_snapshots_checks_and_says_so(service):
    db, broker = service
    assert scheduler.run_daily_strategy() == "completed"
    # $100,000 of cash, $10,000 a position; META is on hold.
    assert sorted(o.symbol for o in broker.orders) == sorted(set(scheduler.TOP_10_SPY) - {"META"})
    assert len(db.get_portfolio_history()) == 1
    assert {t["ticker"] for t in db.get_all_trades()} == {o.symbol for o in broker.orders}
    run, = db.get_runs()
    assert (run["status"], run["problems"], run["trigger"]) == ("completed", [], "scheduled")
    assert run["session_date"] == str(datetime.now(NY).date())


def test_the_record_explains_the_account_after_orders_fill(service):
    """Two evenings with a morning between, through the real sync and account check."""
    db, broker = service
    scheduler.run_daily_strategy()
    for order in list(broker.orders):
        broker.fill(order)
    assert scheduler.run_daily_strategy("manual") == "completed"
    assert all(t["filled_avg_price"] == 100.0 and t["status"] == "filled" for t in db.get_all_trades())
    report = db.get_status("reconciliation")["payload"]
    assert (report["orders"], report["orders_matching"], report["cash_difference"]) == (9, 9, 0)
    assert report["mismatched_dates"] == [] and report["untracked"] == []


def test_an_evening_that_places_an_order_is_not_a_problem(service, monkeypatch):
    """The new order has to be in the copy of the broker's records before the two are compared."""
    db, broker = service
    monkeypatch.setattr(scheduler, "TOP_10_SPY", ["AAPL"])
    scheduler.run_daily_strategy()
    broker.fill(broker.orders[0])
    monkeypatch.setattr(scheduler, "TOP_10_SPY", ["AAPL", "XOM"])
    assert scheduler.run_daily_strategy("manual") == "completed", db.get_runs()[0]["problems"]
    assert [o.status for o in broker.orders] == ["filled", "accepted"]
    report = db.get_status("reconciliation")["payload"]
    assert (report["orders"], report["orders_matching"]) == (2, 2)


def test_a_split_is_a_problem_until_it_is_explained(service, monkeypatch):
    db, broker = service
    monkeypatch.setattr(scheduler, "TOP_10_SPY", ["AAPL"])
    scheduler.run_daily_strategy()
    broker.fill(broker.orders[0])
    broker.positions["AAPL"], broker.price = 400, 25.0
    assert scheduler.run_daily_strategy("manual") == "completed_with_problems"
    assert "AAPL should be 100, is 400" in db.get_runs()[0]["problems"][0]
    split = {"time": datetime.now(timezone.utc).isoformat(), "ticker": "AAPL", "shares": 300, "cash": 0, "why": "-"}
    monkeypatch.setattr("live.known_orders.KNOWN_ADJUSTMENTS", (split,))
    assert scheduler.run_daily_strategy("manual") == "completed", db.get_runs()[0]["problems"]


@pytest.mark.parametrize("differences, expected", [
    ([0, 0, 19.44], False),         # a dividend posted hours before it is paid
    ([0, 19.44, 19.44], True),      # and one that never was
    ([0, 19.44, 7.10], False),      # two different ones on consecutive days
    ([19.44, 7.10, 3.05], True),
    ([19.44, 0], False),
    ([5.0], False),
])
def test_which_cash_differences_are_a_problem(differences, expected):
    from live.account_check import _cash_is_unexplained
    assert _cash_is_unexplained([{"cash_diff": d} for d in differences]) is expected


def test_an_order_nobody_recorded_is_reported_the_same_evening(service):
    from alpaca.trading.enums import OrderSide
    db, broker = service
    scheduler.run_daily_strategy()
    broker.fill(broker.submit_order(SimpleNamespace(
        client_order_id="by-hand", symbol="KO", side=OrderSide.BUY, qty=3)))
    assert scheduler.run_daily_strategy("manual") == "completed_with_problems"
    assert "3 KO" in " ".join(db.get_runs()[0]["problems"])


def test_buys_never_exceed_the_cash(service):
    db, broker = service
    broker.cash = 25_000
    scheduler.run_daily_strategy()
    assert sum(float(o.qty) * broker.price for o in broker.orders) <= 25_000


def test_running_twice_places_nothing_new(service):
    db, broker = service
    scheduler.run_daily_strategy()
    first = len(broker.orders)
    scheduler.run_daily_strategy("manual")
    assert len(broker.orders) == first


def test_one_ticker_failing_is_recorded_and_the_rest_go_on(service):
    db, broker = service
    broker.submit_faults = [("before", api_error(403, "insufficient buying power"))]
    assert scheduler.run_daily_strategy() == "completed_with_problems"
    assert len(broker.orders) == 8
    assert "AAPL not traded" in db.get_runs()[0]["problems"][0]


def test_an_empty_position_list_stops_trading_and_the_snapshot_and_is_recorded(service):
    """July 7, the whole evening."""
    db, broker = service
    broker.positions = {"AAPL": 36, "UNH": 28}
    db.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0, "UNH": 28.0})
    broker.position_reads = [{}] * 100
    assert scheduler.run_daily_strategy() == "completed_with_problems"
    assert not {"AAPL", "UNH"} & {o.symbol for o in broker.orders}
    assert len(db.get_portfolio_history()) == 1
    problems = " ".join(db.get_runs()[0]["problems"])
    assert "AAPL not traded" in problems and "UNH not traded" in problems and "Snapshot refused" in problems


def test_a_failed_broker_sync_is_recorded(service, monkeypatch):
    db, broker = service
    monkeypatch.setattr("live.broker_sync.sync", lambda *a, **k: 1 / 0)
    assert scheduler.run_daily_strategy() == "completed_with_problems"
    assert "Broker sync failed" in db.get_runs()[0]["problems"][0]


def test_an_unexpected_crash_is_recorded_as_a_failed_run(service, monkeypatch):
    db, _ = service
    monkeypatch.setattr("live.executor.TradingClient", lambda *a, **k: 1 / 0)
    assert scheduler.run_daily_strategy() == "failed"
    run, = db.get_runs()
    assert run["status"] == "failed" and "ZeroDivisionError" in run["problems"][0]


def test_a_holiday_is_recorded_and_nothing_is_traded(service):
    db, broker = service
    broker.closed_dates = {str(datetime.now(NY).date())}
    assert scheduler.run_daily_strategy() == "market_closed"
    assert broker.orders == [] and db.get_portfolio_history() == []


# --------------------------------------------------------------- while it was not running

def seen(db, when):
    db.set_status("scheduler", {"first_seen": when.astimezone(timezone.utc).replace(tzinfo=None).isoformat()})


def run_on(db, day, hour=16, minute=30, status="completed", trigger="scheduled"):
    import sqlite3
    run_id = db.start_run(day, trigger)
    db.finish_run(run_id, status)
    started = datetime(day.year, day.month, day.day, hour, minute, 1, tzinfo=NY)
    conn = sqlite3.connect(db.db_path)
    conn.execute("UPDATE scheduler_runs SET started_at=? WHERE id=?",
                 (started.astimezone(timezone.utc).replace(tzinfo=None).isoformat(), run_id))
    conn.commit()
    conn.close()


FRI, MON, TUE = date(2026, 12, 4), date(2026, 12, 7), date(2026, 12, 8)
TUE_EVENING = datetime(2026, 12, 8, 18, 0, tzinfo=NY)


def statuses(db):
    return {r["session_date"]: r["status"] for r in db.get_runs()}


def test_sessions_without_a_run_are_recorded_as_missed(service):
    db, broker = service
    seen(db, datetime(2026, 12, 1, 9, 0, tzinfo=NY))
    for day in (date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), FRI):
        run_on(db, day)
    broker.closed_dates = {str(MON)}  # a holiday, and the weekend, are not missed
    assert scheduler.note_missed_runs(db, broker, TUE_EVENING) is None
    assert statuses(db)[str(TUE)] == "missed" and statuses(db)[str(MON)] == "market_closed"
    assert len(statuses(db)) == 6
    scheduler.note_missed_runs(db, broker, TUE_EVENING)
    assert len(db.get_runs()) == 6  # said once


def test_a_session_run_by_an_older_version_is_not_recorded_as_missed(service):
    """After a rollback and a second release. The older version keeps no list of runs."""
    db, broker = service
    seen(db, datetime(2026, 12, 7, 9, 0, tzinfo=NY))
    conn = connect(db.db_path)
    conn.execute("INSERT INTO execution_logs (timestamp, strategy, ticker, action, reason) "
                 "VALUES ('2026-12-07T21:30:04', 'Momentum', 'AAPL', 'NO_TRADE', 'already_flat')")
    conn.commit()
    conn.close()
    db.log_portfolio_snapshot("Momentum", 1, 1, {}, taken_at="2026-12-07T21:30:09")
    db.log_portfolio_snapshot("Momentum", 1, 1, {}, taken_at="2026-12-08T22:00:00")  # without a decision: not a run
    scheduler.note_missed_runs(db, broker, TUE_EVENING)
    assert statuses(db) == {str(MON): "completed", str(TUE): "missed"}
    assert "older version" in db.get_runs()[1]["problems"][0]


def test_a_run_still_allowed_to_start_late_is_not_called_missed(service):
    """The timer's heartbeat checks too. At 16:31 today's run may be about to start."""
    db, broker = service
    seen(db, datetime(2026, 12, 8, 9, 0, tzinfo=NY))
    for minutes, expected in ((1, {}), (60, {}), (66, {str(TUE): "missed"})):
        now = datetime(2026, 12, 8, 16, 30, tzinfo=NY) + timedelta(minutes=minutes)
        scheduler.note_missed_runs(db, broker, now, grace=scheduler.TOO_LATE)
        assert statuses(db) == expected


def test_the_heartbeat_notices_a_run_that_never_started(service):
    db, broker = service
    seen(db, datetime.now(NY) - timedelta(days=7))
    scheduler.report(broker, db)
    assert "missed" in statuses(db).values()
    broker.get_calendar = lambda request: 1 / 0
    seen(db, datetime.now(NY) - timedelta(days=20))
    scheduler.report(broker, db)  # an unreadable calendar does not stop the heartbeat
    assert db.get_status("account")


def test_a_manual_run_that_morning_does_not_hide_a_missed_evening(service):
    db, broker = service
    seen(db, datetime(2026, 12, 8, 8, 0, tzinfo=NY))
    run_on(db, TUE, hour=8, trigger="manual")
    scheduler.note_missed_runs(db, broker, TUE_EVENING)
    assert db.get_runs()[0]["status"] == "missed"


def test_a_new_service_has_missed_nothing(service):
    db, broker = service
    seen(db, TUE_EVENING)
    scheduler.note_missed_runs(db, broker, TUE_EVENING + timedelta(minutes=1))
    assert db.get_runs() == []


@pytest.mark.parametrize("enabled, expected", [("", None), ("1", TUE)])
def test_todays_run_is_made_up_only_if_asked_to_and_only_once(service, monkeypatch, enabled, expected):
    db, broker = service
    monkeypatch.setenv("CATCH_UP_MISSED_RUN", enabled)
    seen(db, datetime(2026, 12, 8, 9, 0, tzinfo=NY))
    assert scheduler.note_missed_runs(db, broker, TUE_EVENING) == expected
    run_on(db, TUE, hour=18, status="failed", trigger="catch_up")
    assert scheduler.note_missed_runs(db, broker, TUE_EVENING) is None


def test_a_run_cut_short_by_a_crash_is_marked_failed_at_the_next_start(service):
    db, broker = service
    db.start_run(datetime.now(NY).date(), "scheduled")
    scheduler.start_up(db, broker)
    run = db.get_runs()[-1]
    assert run["status"] == "failed" and "stopped before" in run["problems"][0]
    assert db.get_status("scheduler") and db.get_status("account")


# ------------------------------------------------------------------------------ heartbeat

def test_a_heartbeat_publishes_the_account(service):
    db, broker = service
    broker.positions = {"AAPL": 10}
    heartbeat.beat(broker, db)
    account = db.get_status("account")["payload"]
    assert account["value"] == 101_000 and account["positions"][0]["ticker"] == "AAPL"


def test_a_bad_account_reading_is_reported_and_the_last_good_one_kept(service):
    db, broker = service
    broker.positions = {"AAPL": 10}
    db.log_portfolio_snapshot("Momentum", 101_000, 100_000, {"AAPL": 10.0})
    heartbeat.beat(broker, db)
    broker.position_reads = [{}, {}]
    for _ in range(2):
        report = heartbeat.beat(broker, db)
    assert report["failed_reads"] == 2 and "AAPL" not in str(report["first_seen"])
    assert db.get_status("account")["payload"]["value"] == 101_000
    assert heartbeat.beat(broker, db)["failed_reads"] == 0


def test_the_service_gives_up_on_calls_and_reports_after_a_pause(service, monkeypatch):
    """How main() wires it: both could be dropped without any other test noticing."""
    jobs, started = {}, []
    timer = SimpleNamespace(add_job=lambda f, trigger, **kw: jobs.update({kw["id"]: (f, kw)}), start=lambda: None)
    monkeypatch.setattr(scheduler, "BlockingScheduler", lambda **k: timer)
    monkeypatch.setattr(scheduler, "start_up", lambda db, client: started.append(client))
    monkeypatch.setattr("sys.argv", ["scheduler"])
    monkeypatch.setattr("live.log.configure", lambda: None)
    scheduler.main()
    assert type(started[0]._session.get_adapter("https://paper-api.alpaca.markets")).__name__ == "_TimeoutAdapter"
    assert jobs["daily_run"][0] is scheduler.run_daily_strategy
    beat, options = jobs["heartbeat"]
    assert beat is scheduler.report and options["misfire_grace_time"] is None


def test_the_timer_runs_on_weekdays_at_1630_new_york():
    from apscheduler.triggers.cron import CronTrigger
    trigger = CronTrigger(day_of_week="mon-fri", hour=16, minute=30, timezone=NY)
    fires = trigger.get_next_fire_time(None, datetime(2026, 12, 5, 12, tzinfo=NY))
    assert (fires.date(), fires.hour, fires.minute) == (MON, 16, 30)

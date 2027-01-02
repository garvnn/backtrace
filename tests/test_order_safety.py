"""
Failures that have cost this account money or records, and the ones next to them,
injected into a fake broker. Each test says what the account must look like after.
"""

import sqlite3

import pandas as pd
import pytest

from live.database import Database
from live.order_intents import OrderRejected, recover_intents
from live.position_guard import PositionReadError, vanished
from strategies.momentum import MomentumStrategy
from tests.fake_broker import FakeBroker, api_error
from trading.decision import decide
from trading.sizing import SessionBudget

DATA = pd.DataFrame({"Close": [99.0, 100.0]}, index=pd.date_range("2026-07-06", periods=2))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setenv("ALPACA_API_KEY", "test")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test")


@pytest.fixture
def store(tmp_path):
    return Database(str(tmp_path / "t.db"))


def executor(store, broker, ticker="AAPL", **kw):
    from live.executor import StrategyExecutor
    ex = StrategyExecutor(MomentumStrategy(), ticker=ticker, params={"lookback_period": 120}, **kw)
    ex.db, ex.trading_client = store, broker
    return ex


def rows(store, sql):
    conn = sqlite3.connect(store.db_path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def intents(store):
    return {r["client_order_id"]: r["state"] for r in rows(store, "SELECT * FROM order_intents")}


# ------------------------------------------------- a position read that lost something

def test_july_7_empty_position_list_does_not_rebuy(store):
    store.log_portfolio_snapshot("Momentum", 105669.41, 43135.35, {"AAPL": 36.0, "UNH": 28.0})
    broker = FakeBroker({"AAPL": 36, "UNH": 28})
    broker.position_reads = [{}, {}]
    with pytest.raises(PositionReadError):
        executor(store, broker).execute_signal(1, DATA)
    assert broker.orders == []
    assert store.get_execution_logs()[0]["reason"] == "position_read_inconsistent"


def test_a_momentary_empty_read_is_retried(store):
    store.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0})
    broker = FakeBroker({"AAPL": 36})
    broker.position_reads = [{}]
    executor(store, broker).execute_signal(1, DATA)
    assert broker.orders == []
    assert store.get_execution_logs()[0]["reason"] == "already_in_position"


def test_a_holding_that_was_sold_is_allowed_to_be_gone(store):
    store.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0})
    broker = FakeBroker({"AAPL": 36})
    ex = executor(store, broker)
    broker.fill(ex.execute_signal(0, DATA))
    broker.orders[0].client_order_id = "yesterday"
    assert ex.execute_signal(1, DATA) is not None


def test_a_sell_of_only_part_does_not_explain_a_full_disappearance():
    assert vanished({"BRK-B": 20}, {}, [("BRK.B", -5)]) == ["BRK.B"]
    assert vanished({"BRK-B": 20}, {}, [("BRK.B", -20)]) == []


def test_a_position_opened_this_morning_is_not_bought_again(store):
    """It is in no snapshot yet, so comparing with the last snapshot alone misses it."""
    store.log_portfolio_snapshot("Momentum", 100_000, 100_000, {})
    broker = FakeBroker()
    ex = executor(store, broker)
    broker.fill(ex.execute_signal(1, DATA))
    broker.next_day()
    broker.position_reads = [{}, {}]
    with pytest.raises(PositionReadError):
        ex.execute_signal(1, DATA)
    assert len(broker.orders) == 1


def test_a_sell_that_fills_while_the_snapshot_is_taken_does_not_block_the_account(store):
    store.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0, "MSFT": 20.0})
    broker = FakeBroker({"AAPL": 36, "MSFT": 20})
    ex = executor(store, broker)
    broker.fill_during_read = [ex.execute_signal(0, DATA)]
    ex.log_portfolio_snapshot()
    assert store.get_latest_snapshot()["positions"] == {"AAPL": 36.0, "MSFT": 20.0}  # as it was read
    broker.next_day()
    assert ex.log_portfolio_snapshot() == "ok"
    assert store.get_latest_snapshot()["positions"] == {"MSFT": 20.0}


def test_a_partly_filled_sell_that_was_cancelled_still_counts(store):
    """Alpaca may leave filled_at empty on such an order."""
    store.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0})
    broker = FakeBroker({"AAPL": 36})
    ex = executor(store, broker)
    order = ex.execute_signal(0, DATA)
    broker.fill(order)
    order.status, order.filled_at = "canceled", None
    order.canceled_at = pd.Timestamp.now(tz="UTC")
    assert ex.get_current_position() == 0


def test_an_operator_can_accept_a_holding_that_left_without_a_sell(store):
    """A cash merger looks like a vanished holding. Someone has to be able to say so."""
    store.log_portfolio_snapshot("Momentum", 1, 1, {"AAPL": 36.0})
    ex = executor(store, FakeBroker())
    assert ex.log_portfolio_snapshot() is None
    assert ex.log_portfolio_snapshot(accept_vanished=True) == "accepted_by_operator"
    assert ex.get_current_position() == 0


def test_snapshot_refused_when_holdings_vanish_for_good(store):
    store.log_portfolio_snapshot("Momentum", 105669.41, 43135.35, {"AAPL": 36.0})
    broker = FakeBroker({}, cash=43135.33)
    assert executor(store, broker).log_portfolio_snapshot() is None
    assert len(rows(store, "SELECT * FROM portfolio_snapshots")) == 1


# ------------------------------------------------------ state comes from the broker

def test_a_missing_sell_row_no_longer_blocks_entry(store):
    store.log_trade("Momentum", "AAPL", "BUY", 14, price=100, order_id="old")
    broker = FakeBroker()
    executor(store, broker).execute_signal(1, DATA)
    assert [o.symbol for o in broker.orders] == ["AAPL"]


def test_meta_is_held_explicitly(store):
    broker = FakeBroker()
    executor(store, broker, "META").execute_signal(1, DATA)
    assert broker.orders == []
    assert store.get_execution_logs()[0]["reason"] == "entry_held"


def test_a_hold_never_blocks_an_exit():
    assert decide(0, 14, entry_hold="held") == ("SELL", "exit_sell_signal")


def test_second_run_the_same_evening_does_not_double_up(store):
    broker = FakeBroker()
    ex = executor(store, broker)
    ex.execute_signal(1, DATA)
    ex.execute_signal(1, DATA)
    assert len(broker.orders) == 1
    assert store.get_execution_logs()[0]["reason"] == "order_pending"


def test_open_orders_are_read_before_positions(store):
    """Otherwise an order filling between the reads is seen in neither."""
    broker = FakeBroker()
    executor(store, broker).execute_signal(0, DATA)
    assert broker.calls.index("orders") < broker.calls.index("positions")


# ------------------------------------------------------------- submitting an order

def test_timeout_after_acceptance_records_the_order_once(store):
    broker = FakeBroker()
    broker.submit_faults = [("after", TimeoutError("read timed out"))]
    budget = SessionBudget(50_000)
    order = executor(store, broker, session_budget=budget).execute_signal(1, DATA)
    assert len(broker.orders) == 1
    assert [t["order_id"] for t in store.get_all_trades()] == [order.id]
    assert budget.remaining == 40_000


def test_repeated_5xx_with_one_acceptance_records_the_order(store):
    broker = FakeBroker()
    broker.submit_faults = [("after", api_error(504, "gateway timeout"))]
    executor(store, broker).execute_signal(1, DATA)
    assert len(store.get_all_trades()) == 1


def test_rejection_is_recorded_and_leaves_no_trade(store):
    broker = FakeBroker()
    broker.submit_faults = [("before", api_error(403, "insufficient buying power"))]
    with pytest.raises(Exception, match="insufficient"):
        executor(store, broker).execute_signal(1, DATA)
    assert store.get_all_trades() == []
    assert list(intents(store).values()) == ["rejected"]


@pytest.mark.parametrize("fault", [
    api_error(520, "unknown origin error"), api_error(524, "origin timeout"),
    ValueError("could not parse the reply"), api_error(403, "insufficient buying power")])
def test_an_accepted_order_is_never_written_off_as_rejected(store, fault):
    """The 403: a first attempt was accepted, and it used up the cash for the retry."""
    broker = FakeBroker()
    broker.submit_faults = [("after", fault)]
    executor(store, broker).execute_signal(1, DATA)
    assert list(intents(store).values()) == ["submitted"]
    assert len(store.get_all_trades()) == 1


def test_an_order_whose_outcome_is_unknown_stays_pending_and_is_logged(store, monkeypatch):
    broker = FakeBroker()
    broker.submit_faults = [("before", api_error(520, "unknown"))]
    with pytest.raises(Exception, match="unknown"):
        executor(store, broker).execute_signal(1, DATA)
    assert list(intents(store).values()) == ["pending"]
    assert store.get_execution_logs()[0]["reason"] == "order_outcome_unknown"


def test_budget_is_spent_when_an_accepted_order_could_not_be_recorded(store, monkeypatch):
    broker, budget = FakeBroker(cash=12_000), SessionBudget(11_400)
    crash_before_recording(store, broker, monkeypatch, session_budget=budget)
    executor(store, broker, "MSFT", session_budget=budget).execute_signal(1, DATA)
    for order in list(broker.orders):
        broker.fill(order)
    assert broker.cash >= 0


def test_budget_is_given_back_when_an_order_is_refused(store):
    broker, budget = FakeBroker(), SessionBudget(50_000)
    broker.submit_faults = [("before", api_error(403, "insufficient buying power"))]
    with pytest.raises(OrderRejected):
        executor(store, broker, session_budget=budget).execute_signal(1, DATA)
    assert budget.remaining == 50_000


def test_overlapping_runs_record_the_size_the_broker_has(store):
    broker = FakeBroker()
    real = broker.submit_order

    def other_run_first(request):
        store.record_intent(request.client_order_id, "Momentum", "AAPL", "BUY", 95, 100.0)
        return real(request)
    broker.submit_order = other_run_first
    executor(store, broker, session_budget=SessionBudget(1_400)).execute_signal(1, DATA)
    assert store.get_all_trades()[0]["qty"] == broker.orders[0].qty == 14


def test_confirming_twice_at_once_writes_one_trade(store):
    import threading
    for i in range(20):
        store.record_intent(f"id-{i}", "Momentum", "AAPL", "BUY", 1)
        both = [threading.Thread(target=store.confirm_intent, args=(f"id-{i}", f"o-{i}", "accepted"))
                for _ in range(4)]
        [t.start() for t in both], [t.join() for t in both]
    assert len(store.get_all_trades()) == 20


def test_a_reopened_intent_carries_the_new_decision(store):
    store.record_intent("x", "Momentum", "AAPL", "BUY", 5, 90.0, {"lookback_period": 60}, "immediate_intraday")
    store.close_intent("x", "rejected", "no")
    store.record_intent("x", "Momentum", "AAPL", "BUY", 7, 100.0, {"lookback_period": 120}, "queued_next_open")
    store.confirm_intent("x", "o", "accepted")
    t, = store.get_all_trades()
    assert (t["qty"], t["price"], t["params"], t["fill_model"]) == (
        7, 100.0, {"lookback_period": 120}, "queued_next_open")


def test_a_second_run_the_same_evening_counts_the_buys_already_queued(store):
    from live.scheduler import cash_to_spend
    broker = FakeBroker(cash=12_000)
    for _ in range(2):
        budget = SessionBudget(cash_to_spend(broker, store) * 0.95)
        for ticker in ("AAPL", "MSFT", "NVDA"):
            executor(store, broker, ticker, session_budget=budget).execute_signal(1, DATA)
    for order in list(broker.orders):
        broker.fill(order)
    assert broker.cash >= 0


def test_a_second_real_order_on_one_day_is_still_refused(store):
    broker = FakeBroker()
    ex = executor(store, broker)
    broker.fill(ex.execute_signal(1, DATA))
    broker.positions.clear()
    with pytest.raises(Exception, match="client_order_id"):
        ex.execute_signal(1, DATA)
    assert len(broker.orders) == len(store.get_all_trades()) == 1


# ------------------------------------------------------------ crash, then recovery

def crash_before_recording(store, broker, monkeypatch, **kw):
    def die(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")
    with monkeypatch.context() as m:
        m.setattr(store, "confirm_intent", die)
        with pytest.raises(sqlite3.OperationalError):
            executor(store, broker, **kw).execute_signal(1, DATA)


def test_order_lost_in_a_crash_is_recovered_by_the_next_run(store, monkeypatch):
    broker = FakeBroker()
    crash_before_recording(store, broker, monkeypatch)
    assert store.get_all_trades() == [] and len(broker.orders) == 1
    assert [o for _, o in recover_intents(store, broker, log=lambda m: None)] == ["recovered"]
    trade, = store.get_all_trades()
    assert (trade["order_id"], trade["price"], trade["record_source"]) == ("order-1", 100.0, "recovered")
    assert recover_intents(store, broker) == []
    assert len(store.get_all_trades()) == 1


def test_intent_that_never_reached_the_broker_is_closed_not_resubmitted(store):
    store.record_intent("Momentum-AAPL-20260317-BUY", "Momentum", "AAPL", "BUY", 54, 181.93)
    broker = FakeBroker()
    recover_intents(store, broker, log=lambda m: None)
    assert intents(store) == {"Momentum-AAPL-20260317-BUY": "not_submitted"}
    assert broker.orders == [] and store.get_all_trades() == []


def test_unreachable_broker_leaves_the_intent_pending(store, monkeypatch):
    store.record_intent("x", "Momentum", "AAPL", "BUY", 54)
    broker = FakeBroker()
    monkeypatch.setattr(broker, "get_order_by_client_id",
                        lambda c: (_ for _ in ()).throw(TimeoutError("down")))
    recover_intents(store, broker, log=lambda m: None)
    assert intents(store) == {"x": "pending"}


def test_trade_row_and_intent_settle_together(store):
    """If the trades insert fails, the intent must stay pending, not half-settled."""
    store.record_intent("x", "Momentum", "AAPL", "BUY", 54)
    conn = sqlite3.connect(store.db_path)
    conn.execute("CREATE TRIGGER t BEFORE UPDATE ON order_intents "
                 "BEGIN SELECT RAISE(ABORT, 'injected'); END")
    conn.commit()
    conn.close()
    with pytest.raises(sqlite3.Error):
        store.confirm_intent("x", "o1", "accepted")
    assert store.get_all_trades() == [] and intents(store) == {"x": "pending"}

"""
Tests for live/broker_sync.py against a throwaway SQLite file (no network).
"""

import json
import sqlite3

import pytest

from live.broker_sync import (
    apply_sync,
    hold_signal_changing_restores,
    plan_counts,
    plan_sync,
    read_state,
)
from live.database import Database


def order(oid, symbol, side, qty, avg, created, filled, status="filled", coid=None):
    return {"id": oid, "client_order_id": coid or f"c-{oid}", "symbol": symbol,
            "side": f"OrderSide.{side.upper()}", "qty": str(qty), "filled_qty": str(qty),
            "filled_avg_price": None if avg is None else str(avg),
            "status": f"OrderStatus.{status.upper()}", "created_at": created, "filled_at": filled}


def fill(aid, oid, symbol, side, qty, price, ts):
    return {"id": aid, "activity_type": "FILL", "order_id": oid, "symbol": symbol, "side": side,
            "qty": str(qty), "price": str(price), "transaction_time": ts}


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "sync.db")
    Database(path)
    conn = sqlite3.connect(path)
    # trade 1: BUY recorded, never settled, price known
    # trade 2: SELL recorded, already settled, no reference price
    conn.executemany(
        "INSERT INTO trades (id, timestamp, strategy, ticker, side, qty, price, order_id, status, "
        "filled_qty, filled_avg_price) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        [(1, "2026-04-01T20:30:01", "Momentum", "AAPL", "BUY", 10, 100.0, "o1", "accepted",
          None, None),
         (2, "2026-04-03T20:30:02", "Momentum", "AAPL", "SELL", 10, None, "o2", "filled",
          10, 104.0)])
    logs = [
        ("2026-04-01T20:30:01", "AAPL", "BUY", "entry_buy_signal", {"price": 100.0}),
        ("2026-04-03T20:30:01", "AAPL", "SELL", "exit_sell_signal", {"price": 105.0}),
        # The decision behind a deleted row: order o3 has no trades row.
        ("2026-04-06T20:30:05", "MSFT", "BUY", "entry_buy_signal", {"price": 400.0}),
    ]
    conn.executemany(
        "INSERT INTO execution_logs (timestamp, strategy, ticker, signal, action, reason, "
        "details_json) VALUES (?, 'Momentum', ?, '1', ?, ?, ?)",
        [(ts, tk, act, reason, json.dumps(d)) for ts, tk, act, reason, d in logs])
    conn.commit()
    conn.close()
    return path


ORDERS = [
    order("o1", "AAPL", "buy", 10, 101.0, "2026-04-01T20:30:01Z", "2026-04-02T13:30:00Z"),
    order("o2", "AAPL", "sell", 10, 104.0, "2026-04-03T20:30:01Z", "2026-04-06T13:30:00Z"),
    order("o3", "MSFT", "buy", 5, 401.0, "2026-04-06T20:30:05Z", "2026-04-07T13:30:00Z"),
    # A stray order with no logged decision (a test order): mirrored, never restored.
    order("o4", "AAPL", "buy", 1, 102.0, "2026-04-08T02:03:00Z", "2026-04-08T13:30:00Z"),
]
ACTS = [
    fill("f1", "o1", "AAPL", "buy", 4, 100.5, "2026-04-02T13:30:00Z"),
    fill("f2", "o1", "AAPL", "buy", 6, 101.3333, "2026-04-02T13:30:01Z"),
    {"id": "d1", "activity_type": "DIV", "net_amount": "2.50", "symbol": "AAPL",
     "created_at": "2026-04-05T15:00:00Z", "description": "Cash DIV"},
    {"id": "n1", "activity_type": "NC", "net_amount": "0", "created_at": "2026-04-05T15:00:00Z"},
]


def plan_for(path, orders=ORDERS, acts=ACTS):
    trades, logs, known = read_state(path)
    return trades, plan_sync(trades, logs, known, orders, acts)


def trades_by_id(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM trades")}
    conn.close()
    return rows


def test_plan_settles_fills_recovers_prices_and_restores(db):
    _, plan = plan_for(db)
    assert [f["trade_id"] for f in plan["fills"] if "filled_avg_price" in f] == [1]
    assert {f["trade_id"] for f in plan["fills"] if "filled_at" in f} == {1, 2}
    assert [(r["trade_id"], r["price"]) for r in plan["reference_prices"]] == [(2, 105.0)]
    assert [r["order_id"] for r in plan["restores"]] == ["o3"]
    counts = plan_counts(plan)
    assert counts["broker_orders"] == 4
    assert counts["broker_executions"] == 2
    assert counts["broker_cash_activities"] == 1  # NC moves no cash


def test_apply_labels_every_supplied_value(db):
    _, plan = plan_for(db)
    apply_sync(db, plan)
    t = trades_by_id(db)
    assert t[1]["filled_avg_price"] == 101.0 and t[1]["fill_source"] == "broker_sync"
    assert t[1]["status"] == "filled" and t[1]["filled_at"] == "2026-04-02T13:30:00Z"
    assert t[2]["price"] == 105.0 and t[2]["price_source"] == "decision_log"
    restored = [r for r in t.values() if r["record_source"] == "restored"]
    assert len(restored) == 1
    r = restored[0]
    assert (r["ticker"], r["side"], r["qty"], r["price"], r["filled_avg_price"]) == \
        ("MSFT", "BUY", 5.0, 400.0, 401.0)
    assert r["timestamp"] == "2026-04-06T20:30:05"


def test_original_values_are_never_overwritten(db):
    _, plan = plan_for(db)
    apply_sync(db, plan)
    t = trades_by_id(db)
    # trade 2 already had its fill; the sync must not rewrite it or claim it.
    assert t[2]["filled_avg_price"] == 104.0 and t[2]["fill_source"] is None
    # A value written between planning and applying is left alone.
    _, plan = plan_for(db)
    conn = sqlite3.connect(db)
    conn.execute("UPDATE trades SET filled_avg_price = NULL, filled_at = NULL WHERE id = 1")
    conn.commit()
    _, plan = plan_for(db)
    conn.execute("UPDATE trades SET filled_avg_price = 99.0 WHERE id = 1")
    conn.commit()
    conn.close()
    apply_sync(db, plan)
    assert trades_by_id(db)[1]["filled_avg_price"] == 99.0


def test_second_run_is_a_no_op(db):
    _, plan = plan_for(db)
    apply_sync(db, plan)
    _, again = plan_for(db)
    assert not any(plan_counts(again).values())


def test_order_status_change_updates_the_mirror(db):
    pending = [dict(ORDERS[0], status="OrderStatus.ACCEPTED", filled_avg_price=None,
                    filled_qty="0", filled_at=None)]
    _, plan = plan_for(db, orders=pending, acts=[])
    apply_sync(db, plan)
    _, plan = plan_for(db, orders=ORDERS[:1], acts=[])
    assert [r["order_id"] for r in plan["broker_order_updates"]] == ["o1"]


def test_decision_outside_window_is_not_matched(db):
    late = [dict(ORDERS[2], created_at="2026-04-06T20:31:00Z")]
    _, plan = plan_for(db, orders=late, acts=[])
    assert plan["restores"] == []


def test_restore_that_changes_last_signal_is_held(db):
    # MSFT's last executed signal is None today; restoring o3 would make it BUY.
    trades, plan = plan_for(db)
    kept, held = hold_signal_changing_restores(trades, plan)
    assert [r["order_id"] for r in held] == ["o3"] and kept["restores"] == []
    kept, held = hold_signal_changing_restores(trades, plan, allow=["MSFT"])
    assert held == [] and [r["order_id"] for r in kept["restores"]] == ["o3"]


def test_restore_that_leaves_last_signal_alone_goes_ahead(db):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO trades (timestamp, strategy, ticker, side, qty, order_id, status) "
                 "VALUES ('2026-05-01T20:30:00', 'Momentum', 'MSFT', 'BUY', 5, 'o9', 'filled')")
    conn.commit()
    conn.close()
    trades, plan = plan_for(db)
    kept, held = hold_signal_changing_restores(trades, plan)
    assert held == [] and [r["order_id"] for r in kept["restores"]] == ["o3"]


@pytest.mark.parametrize("ended", ["expired", "canceled", "rejected"])
def test_an_order_that_ended_without_a_fill_does_not_stay_open(db, ended):
    unfilled = [order("o1", "AAPL", "buy", 10, None, "2026-04-01T20:30:01Z", None, status=ended)]
    unfilled[0]["filled_qty"] = "0"
    _, plan = plan_for(db, unfilled, [])
    apply_sync(db, plan)
    trade = trades_by_id(db)[1]
    assert (trade["status"], trade["filled_avg_price"], trade["filled_qty"]) == (ended, None, None)
    assert plan_for(db, unfilled, [])[1]["fills"] == []


def test_a_partly_filled_order_is_settled_only_when_it_is_over(db):
    part = [order("o1", "AAPL", "buy", 10, 100.0, "2026-04-01T20:30:01Z", None, status="partially_filled")]
    part[0]["filled_qty"] = "4"
    apply_sync(db, plan_for(db, part, [])[1])
    assert trades_by_id(db)[1]["filled_avg_price"] is None
    apply_sync(db, plan_for(db)[1])
    trade = trades_by_id(db)[1]
    assert (trade["status"], trade["filled_qty"], trade["filled_avg_price"]) == ("filled", 10, 101.0)

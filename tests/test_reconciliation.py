"""
Synthetic tests for analytics/reconciliation (no network, no database).
"""

from datetime import timezone

from analytics.reconciliation import (
    cash_events,
    daily_comparison,
    fill_events,
    order_checks,
    parse_ts,
    reconcile,
    replay,
    untracked_orders,
)


def snap(ts, cash, positions):
    return {"timestamp": ts, "strategy": "Momentum", "portfolio_value": 0.0,
            "cash": cash, "positions": positions}


def fill(aid, ts, order_id, symbol, side, qty, price):
    return {"id": aid, "activity_type": "FILL", "transaction_time": ts, "type": "fill",
            "order_id": order_id, "symbol": symbol, "side": side,
            "qty": str(qty), "price": str(price)}


def order(oid, symbol, side, qty, avg, filled_at, client_order_id=None):
    return {"id": oid, "symbol": symbol, "side": f"OrderSide.{side.upper()}", "qty": str(qty),
            "filled_qty": str(qty), "filled_avg_price": str(avg), "status": "filled",
            "filled_at": filled_at, "submitted_at": filled_at,
            "client_order_id": client_order_id or oid}


def trade(tid, order_id, ticker, side, qty, price=None, stored=None):
    return {"id": tid, "order_id": order_id, "ticker": ticker, "side": side, "qty": qty,
            "price": price, "filled_avg_price": stored}


SNAPS = [
    snap("2026-03-17T21:30:00", 1000.0, {"XOM": 2.0}),
    snap("2026-03-18T21:30:00", 800.0, {"XOM": 2.0, "AAPL": 2.0}),
    snap("2026-03-19T21:30:00", 1005.0, {"XOM": 2.0}),
]
ACTS = [
    # One order filled in two pieces: 2 AAPL at a VWAP of 100.
    fill("a1", "2026-03-18T13:30:00Z", "o1", "AAPL", "buy", 1, 99.5),
    fill("a2", "2026-03-18T13:30:01Z", "o1", "AAPL", "buy", 1, 100.5),
    fill("a3", "2026-03-19T13:30:00Z", "o2", "AAPL", "sell", 2, 102.0),
    {"id": "d1", "activity_type": "DIV", "created_at": "2026-03-19T15:00:00Z", "net_amount": "1.00"},
    {"id": "f1", "activity_type": "FEE", "created_at": "2026-03-19T16:00:00Z", "net_amount": "-0.00"},
    {"id": "n1", "activity_type": "NC", "created_at": "2026-03-19T16:00:00Z", "net_amount": "0", "qty": "2"},
]


def test_parse_ts_treats_naive_as_utc():
    assert parse_ts("2026-03-17T21:30:00").tzinfo == timezone.utc
    assert parse_ts("2026-03-17T21:30:00Z") == parse_ts("2026-03-17T21:30:00")


def test_replay_applies_partial_fills_and_cash_in_time_order():
    rows = daily_comparison(replay(SNAPS, fill_events(ACTS) + cash_events(ACTS)))
    assert [r["positions_match"] for r in rows] == [True, True, True]
    assert [r["cash_diff"] for r in rows] == [0.0, 0.0, 0.0]


def test_replay_ignores_events_before_first_snapshot():
    early = fill("a0", "2026-03-17T13:30:00Z", "o0", "TSLA", "buy", 5, 10.0)
    rows = daily_comparison(replay(SNAPS, fill_events(ACTS + [early]) + cash_events(ACTS)))
    assert all(r["positions_match"] for r in rows)


def test_missing_execution_shows_up_as_a_position_and_cash_mismatch():
    rows = daily_comparison(replay(SNAPS, fill_events(ACTS[:2]) + cash_events(ACTS)))
    last = rows[-1]
    assert not last["positions_match"]
    assert last["position_diff"] == {"AAPL": (2.0, 0.0)}
    assert last["cash_diff"] == -204.0


def test_daily_comparison_uses_last_snapshot_of_the_day():
    snaps = SNAPS[:1] + [snap("2026-03-18T15:00:00", 1000.0, {"XOM": 2.0})] + SNAPS[1:]
    rows = daily_comparison(replay(snaps, fill_events(ACTS) + cash_events(ACTS)))
    assert [r["date"] for r in rows] == ["2026-03-17", "2026-03-18", "2026-03-19"]
    assert rows[1]["timestamp"] == "2026-03-18T21:30:00"


def test_order_checks_compare_vwap_and_stored_fill():
    orders = [order("o1", "AAPL", "buy", 2, 100.0, "2026-03-18T13:30:01Z"),
              order("o2", "AAPL", "sell", 2, 102.0, "2026-03-19T13:30:00Z")]
    trades = [trade(1, "o1", "AAPL", "BUY", 2, price=99.0, stored=100.0),
              trade(2, "o2", "AAPL", "SELL", 2, stored=None),
              trade(3, "missing", "AAPL", "BUY", 1)]
    rows = {r["trade_id"]: r for r in order_checks(trades, orders, ACTS)}
    assert rows[1]["n_executions"] == 2 and rows[1]["vwap_match"] and rows[1]["stored_fill_match"]
    assert rows[2]["stored_fill_match"] is None and rows[2]["alpaca_fill"] == 102.0
    assert rows[3]["found"] is False


def test_order_checks_flag_wrong_stored_fill_and_identity():
    orders = [order("o1", "AAPL", "buy", 2, 100.0, "2026-03-18T13:30:01Z")]
    rows = order_checks([trade(1, "o1", "AAPL", "SELL", 2, stored=101.0)], orders, ACTS)
    assert rows[0]["stored_fill_match"] is False
    assert rows[0]["identity_match"] is False


def test_untracked_orders_only_after_start():
    orders = [order("o1", "AAPL", "buy", 2, 100.0, "2026-03-18T13:30:01Z"),
              order("x1", "NVDA", "buy", 1, 50.0, "2026-03-18T13:31:00Z"),
              order("x0", "TSLA", "buy", 1, 10.0, "2026-03-17T13:31:00Z")]
    out = untracked_orders([trade(1, "o1", "AAPL", "BUY", 2)], orders,
                           parse_ts(SNAPS[0]["timestamp"]))
    assert [o["order_id"] for o in out] == ["x1"]


def test_reconcile_summary_counts():
    orders = [order("o1", "AAPL", "buy", 2, 100.0, "2026-03-18T13:30:01Z"),
              order("o2", "AAPL", "sell", 2, 102.0, "2026-03-19T13:30:00Z")]
    trades = [trade(1, "o1", "AAPL", "BUY", 2, price=99.0, stored=100.0),
              trade(2, "o2", "AAPL", "SELL", 2)]
    r = reconcile(trades, SNAPS, orders, ACTS)
    assert r["orders"]["missing_fills_recoverable"] == 1
    assert r["orders"]["missing_reference_price"] == [2]
    assert r["orders"]["executions_for_tracked_orders"] == 3
    assert r["replays"]["all_alpaca_executions"]["positions_matched"] == 3
    assert r["cash_activity_after_start"] == {"DIV": 1.0, "FEE": 0.0}
    assert r["untracked_orders"] == []

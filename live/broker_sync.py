"""
Keep the database in step with what Alpaca actually executed.

The trades table is written at decision time and records what the application
meant to do. Alpaca's order history and account activities record what happened.
This module mirrors the broker side into broker_orders, broker_executions and
broker_cash_activities, and uses it to fill gaps in trades:

  - fill prices and fill times for orders that were never settled;
  - decision-time reference prices recovered from execution_logs;
  - trades rows that were deleted, rebuilt from the broker order plus the
    decision the executor logged when it placed it (marked record_source='restored').

It runs daily from the scheduler, and its first run backfills all history: there
is one mechanism, not a live path and a separate repair script.

Rules:
  - It only fills empty fields and inserts missing rows. An original value is never
    overwritten, and every value it supplies is labelled with its source.
  - plan_sync() is pure and apply_sync() only executes a plan, so a dry run
    (plan, print, stop) exercises exactly the code a real run does.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from analytics.reconciliation import CASH_ACTIVITY_TYPES, norm_side, norm_symbol, parse_ts

# Alpaca history before this predates the recorded track record (the first
# snapshot is 2026-03-17); it is mirrored too, so the account is complete.
SYNC_SINCE = datetime(2026, 1, 1, tzinfo=timezone.utc)

# How close a logged decision must be to the broker's created_at for a broker
# order to be attributed to it. The executor logs then submits within ~1s.
DECISION_MATCH_SECONDS = 5

FILLED = "filled"
#: An order in one of these will not change again.
FINAL_STATUSES = {FILLED, "canceled", "expired", "rejected", "replaced"}


# --------------------------------------------------------------------------- fetch

def fetch_orders(client, since=SYNC_SINCE):
    """Every order on the account since `since`, oldest first, as JSON dicts."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    orders, seen, after = [], set(), since
    while True:
        batch = client.get_orders(GetOrdersRequest(
            status=QueryOrderStatus.ALL, after=after, limit=500, direction="asc", nested=False))
        new = [o for o in batch if str(o.id) not in seen]
        if not new:
            break
        for o in new:
            seen.add(str(o.id))
            orders.append(o.model_dump(mode="json"))
        after = new[-1].submitted_at
        if len(batch) < 500:
            break
    return orders


def fetch_activities(client, since=SYNC_SINCE):
    """Every account activity since `since` (fills, dividends, fees, ...), oldest first."""
    acts, token = [], None
    while True:
        params = {"direction": "asc", "page_size": 100, "after": since.isoformat()}
        if token:
            params["page_token"] = token
        batch = client.get("/account/activities", params)
        if not batch:
            break
        acts.extend(batch)
        token = batch[-1]["id"]
        if len(batch) < 100:
            break
    return acts


# --------------------------------------------------------------------------- read

def read_state(db_path):
    """What plan_sync needs from the database, as plain dicts."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        trades = [dict(r) for r in conn.execute(
            "SELECT id, timestamp, strategy, ticker, side, qty, price, order_id, status, "
            "filled_qty, filled_avg_price, filled_at, price_source, record_source FROM trades")]
        logs = [dict(r) for r in conn.execute(
            "SELECT id, timestamp, strategy, ticker, action, reason, details_json "
            "FROM execution_logs WHERE action IN ('BUY', 'SELL')")]
        known = {
            "broker_orders": {r[0]: r[1] for r in conn.execute(
                "SELECT order_id, status FROM broker_orders")},
            "broker_executions": {r[0] for r in conn.execute(
                "SELECT activity_id FROM broker_executions")},
            "broker_cash_activities": {r[0] for r in conn.execute(
                "SELECT activity_id FROM broker_cash_activities")},
        }
    finally:
        conn.close()
    for log in logs:
        try:
            log["details"] = json.loads(log.pop("details_json") or "null") or {}
        except (TypeError, json.JSONDecodeError):
            log["details"] = {}
    return trades, logs, known


# --------------------------------------------------------------------------- plan

def _f(x):
    return None if x is None else float(x)


def _order_row(o):
    return {
        "order_id": str(o["id"]),
        "client_order_id": o.get("client_order_id"),
        "symbol": norm_symbol(o["symbol"]),
        "side": norm_side(o["side"]),
        "qty": _f(o.get("qty")),
        "filled_qty": _f(o.get("filled_qty")),
        "filled_avg_price": _f(o.get("filled_avg_price")),
        "status": norm_side(o["status"]),
        "created_at": o.get("created_at"),
        "filled_at": o.get("filled_at"),
    }


def _match_decision(logs, ticker, side, when, used):
    """The BUY/SELL decision for (ticker, side) logged closest to `when`, within the window."""
    best, best_gap = None, None
    for log in logs:
        if log["id"] in used or norm_symbol(log["ticker"]) != norm_symbol(ticker):
            continue
        if log["action"].lower() != side.lower():
            continue
        gap = abs((parse_ts(log["timestamp"]) - when).total_seconds())
        if gap <= DECISION_MATCH_SECONDS and (best_gap is None or gap < best_gap):
            best, best_gap = log, gap
    return best


def plan_sync(trades, logs, known, orders, activities):
    """
    Work out every change needed, without touching the database.

    Returns a dict of lists, each entry self-describing, so a dry run can print it
    and apply_sync() can execute it.
    """
    plan = {"broker_orders": [], "broker_order_updates": [], "broker_executions": [],
            "broker_cash_activities": [], "fills": [], "reference_prices": [], "restores": []}

    # Broker mirror.
    for o in orders:
        row = _order_row(o)
        prev = known["broker_orders"].get(row["order_id"], "missing")
        if prev == "missing":
            plan["broker_orders"].append(row)
        elif prev != row["status"]:
            plan["broker_order_updates"].append(row)
    for a in activities:
        if a.get("activity_type") == "FILL" and a["id"] not in known["broker_executions"]:
            plan["broker_executions"].append({
                "activity_id": a["id"], "order_id": a["order_id"],
                "symbol": norm_symbol(a["symbol"]), "side": norm_side(a["side"]),
                "qty": float(a["qty"]), "price": float(a["price"]),
                "transaction_time": a["transaction_time"]})
        elif (a.get("activity_type") in CASH_ACTIVITY_TYPES
              and a["id"] not in known["broker_cash_activities"]):
            plan["broker_cash_activities"].append({
                "activity_id": a["id"], "activity_type": a["activity_type"],
                "net_amount": float(a["net_amount"]), "symbol": a.get("symbol"),
                "effective_at": a.get("created_at") or f"{a['date']}T00:00:00Z",
                "description": a.get("description")})

    by_id = {str(o["id"]): _order_row(o) for o in orders}
    used_logs = set()

    # Existing trades: settle fills, recover reference prices.
    for t in trades:
        o = by_id.get(t.get("order_id") or "")
        # Only once the order is over. A price taken from a partly filled order would be
        # kept, and an order that ended without a fill would look open for ever.
        if o and o["status"] in FINAL_STATUSES:
            change = {}
            if t["filled_avg_price"] is None and o["filled_avg_price"] is not None:
                change.update(filled_qty=o["filled_qty"], filled_avg_price=o["filled_avg_price"])
            if t.get("filled_at") is None and o["filled_at"]:
                change["filled_at"] = o["filled_at"]
            if norm_side(t["status"]) != o["status"]:
                change["status"] = o["status"]
            if change:
                plan["fills"].append({"trade_id": t["id"], "ticker": t["ticker"],
                                      "side": t["side"], **change})
        log = _match_decision(logs, t["ticker"], t["side"], parse_ts(t["timestamp"]), used_logs)
        if log:
            used_logs.add(log["id"])
            if t["price"] is None and log["details"].get("price") is not None:
                plan["reference_prices"].append({
                    "trade_id": t["id"], "ticker": t["ticker"], "side": t["side"],
                    "price": float(log["details"]["price"]), "log_id": log["id"]})

    # Broker orders with no trades row: restore only when the executor logged the
    # decision that placed it. Anything else (a test order, a second process)
    # stays in broker_orders alone and is never presented as a strategy trade.
    tracked = {t.get("order_id") for t in trades}
    for oid, o in by_id.items():
        if oid in tracked or o["status"] != FILLED or not o["created_at"]:
            continue
        log = _match_decision(logs, o["symbol"], o["side"], parse_ts(o["created_at"]), used_logs)
        if not log:
            continue
        used_logs.add(log["id"])
        d = log["details"]
        plan["restores"].append({
            "timestamp": log["timestamp"], "strategy": log["strategy"], "ticker": log["ticker"],
            "side": log["action"], "qty": o["filled_qty"],
            "price": _f(d.get("price")), "order_id": oid, "status": o["status"],
            "client_order_id": o["client_order_id"], "filled_qty": o["filled_qty"],
            "filled_avg_price": o["filled_avg_price"], "filled_at": o["filled_at"],
            "log_id": log["id"]})
    return plan


def plan_counts(plan):
    return {k: len(v) for k, v in plan.items()}


# --------------------------------------------------------------------------- apply

def apply_sync(db_path, plan, now=None):
    """
    Execute a plan in one transaction. An UPDATE of a value is guarded by "IS NULL", so
    one written since the plan was made is left alone. An order's status is the exception:
    it is replaced by the status the order ended with.
    """
    now = now or datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        for r in plan["broker_orders"]:
            cur.execute(
                "INSERT OR IGNORE INTO broker_orders (order_id, client_order_id, symbol, side, qty, "
                "filled_qty, filled_avg_price, status, created_at, filled_at, synced_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (r["order_id"], r["client_order_id"], r["symbol"], r["side"], r["qty"],
                 r["filled_qty"], r["filled_avg_price"], r["status"], r["created_at"],
                 r["filled_at"], now))
        for r in plan["broker_order_updates"]:
            cur.execute(
                "UPDATE broker_orders SET status=?, filled_qty=?, filled_avg_price=?, filled_at=?, "
                "synced_at=? WHERE order_id=?",
                (r["status"], r["filled_qty"], r["filled_avg_price"], r["filled_at"], now,
                 r["order_id"]))
        for r in plan["broker_executions"]:
            cur.execute(
                "INSERT OR IGNORE INTO broker_executions (activity_id, order_id, symbol, side, qty, "
                "price, transaction_time, synced_at) VALUES (?,?,?,?,?,?,?,?)",
                (r["activity_id"], r["order_id"], r["symbol"], r["side"], r["qty"], r["price"],
                 r["transaction_time"], now))
        for r in plan["broker_cash_activities"]:
            cur.execute(
                "INSERT OR IGNORE INTO broker_cash_activities (activity_id, activity_type, "
                "net_amount, symbol, effective_at, description, synced_at) VALUES (?,?,?,?,?,?,?)",
                (r["activity_id"], r["activity_type"], r["net_amount"], r["symbol"],
                 r["effective_at"], r["description"], now))
        for r in plan["fills"]:
            if "filled_avg_price" in r:
                cur.execute(
                    "UPDATE trades SET filled_qty=?, filled_avg_price=?, "
                    "fill_source='broker_sync', reconciled_at=? "
                    "WHERE id=? AND filled_avg_price IS NULL",
                    (r["filled_qty"], r["filled_avg_price"], now, r["trade_id"]))
            if "status" in r:
                cur.execute("UPDATE trades SET status=? WHERE id=?", (r["status"], r["trade_id"]))
            if "filled_at" in r:
                cur.execute("UPDATE trades SET filled_at=? WHERE id=? AND filled_at IS NULL",
                            (r["filled_at"], r["trade_id"]))
        for r in plan["reference_prices"]:
            cur.execute(
                "UPDATE trades SET price=?, price_source='decision_log' WHERE id=? AND price IS NULL",
                (r["price"], r["trade_id"]))
        for r in plan["restores"]:
            if cur.execute("SELECT 1 FROM trades WHERE order_id=?", (r["order_id"],)).fetchone():
                continue
            cur.execute(
                "INSERT INTO trades (timestamp, strategy, ticker, side, qty, price, order_id, "
                "status, client_order_id, filled_qty, filled_avg_price, filled_at, reconciled_at, "
                "fill_source, price_source, record_source) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'broker_sync',?, 'restored')",
                (r["timestamp"], r["strategy"], r["ticker"], r["side"], r["qty"], r["price"],
                 r["order_id"], r["status"], r["client_order_id"], r["filled_qty"],
                 r["filled_avg_price"], r["filled_at"], now,
                 "decision_log" if r["price"] is not None else None))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------------- safety

def last_signals(trades, strategy="Momentum"):
    """{ticker: 'BUY'|'SELL'} from the latest trade per ticker, as the executor reads it."""
    latest = {}
    for t in sorted(trades, key=lambda t: parse_ts(t["timestamp"])):
        if t["strategy"] == strategy:
            latest[norm_symbol(t["ticker"])] = t["side"].upper()
    return latest


def signal_changes(trades, plan, strategy="Momentum"):
    """
    Tickers whose last executed signal would change after the plan's restores.

    The executor reads the latest trades row per ticker to decide whether a signal
    is new. A restored row that became the latest one would change tomorrow's
    decision, so sync() refuses to apply such a plan.
    """
    before = last_signals(trades, strategy)
    after = last_signals(trades + [dict(r, id=None) for r in plan["restores"]], strategy)
    return {k: (before.get(k), after.get(k)) for k in after if before.get(k) != after.get(k)}


def hold_signal_changing_restores(trades, plan, allow=()):
    """
    Remove restores that would change a ticker's last executed signal, unless the
    ticker is in `allow`. Returns (plan, held). Such a restore changes what the
    executor does next, which is a trading decision, so the sync never makes it alone.
    """
    flips = signal_changes(trades, plan)
    held_tickers = {t for t in flips if t not in {norm_symbol(a) for a in allow}}
    if not held_tickers:
        return plan, []
    keep = [r for r in plan["restores"] if norm_symbol(r["ticker"]) not in held_tickers]
    held = [r for r in plan["restores"] if norm_symbol(r["ticker"]) in held_tickers]
    return dict(plan, restores=keep), held


def sync(db_path, client, apply=True, allow_signal_change=(), log=print):
    """
    Fetch, plan, and (unless apply=False) apply. Returns (plan, held_restores).

    allow_signal_change names tickers whose held restore may go ahead; see
    hold_signal_changing_restores.
    """
    orders, activities = fetch_orders(client), fetch_activities(client)
    trades, logs, known = read_state(db_path)
    plan, held = hold_signal_changing_restores(
        trades, plan_sync(trades, logs, known, orders, activities), allow_signal_change)
    log(f"Broker sync plan: {plan_counts(plan)}")
    for r in held:
        log(f"HELD restore {r['side']} {r['ticker']} order {r['order_id']}: it would change the "
            f"executor's last signal for {r['ticker']}. Apply by hand if intended.")
    if apply:
        apply_sync(db_path, plan)
    return plan, held

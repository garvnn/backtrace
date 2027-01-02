"""
Does the record still explain the account? Run after every session.

Replays every mirrored fill, dividend and fee from the first snapshot and compares the
result with each day's snapshot (analytics/reconciliation.py). This is the check that
found ten missing orders; here it runs daily, so the next one is found the same evening.
"""

from analytics.reconciliation import (
    cash_events,
    daily_comparison,
    fill_events,
    order_checks,
    parse_ts,
    replay,
    untracked_orders,
)
from live import known_orders

CENT = 0.01


def _adjustments():
    return [{"time": parse_ts(a["time"]), "kind": "fill", "id": f"adjustment-{i}", "symbol": a["ticker"],
             "qty": float(a["shares"]), "cash": float(a["cash"])} for i, a in enumerate(known_orders.KNOWN_ADJUSTMENTS)]


def _cash_is_unexplained(days):
    """
    Alpaca can post a dividend hours before it reaches cash, so one day's difference is
    normal. The same one twice is not, and neither are three in a row of any size.
    """
    off = [d["cash_diff"] for d in days[-3:]]
    same_twice = len(off) > 1 and abs(off[-1]) > CENT and abs(off[-1] - off[-2]) <= CENT
    return same_twice or (len(off) == 3 and all(abs(d) > CENT for d in off))


def check_account(db):
    """
    (report, problems). report is JSON-ready and served as it is; problems are sentences.

    Call after a broker sync, so that the mirror is current.
    """
    snapshots, trades = db.get_portfolio_history(), db.get_all_trades()
    orders, activities = db.broker_records()
    if not snapshots or not orders:
        return None, []
    days = daily_comparison(replay(snapshots, fill_events(activities) + cash_events(activities) + _adjustments()))
    untracked = untracked_orders(trades, orders, parse_ts(snapshots[0]["timestamp"]))
    checks = order_checks(trades, orders, activities)
    last = days[-1]
    report = {
        "from": days[0]["date"], "to": last["date"], "days": len(days),
        "days_matched": sum(d["positions_match"] for d in days),
        "mismatched_dates": [d["date"] for d in days if not d["positions_match"]],
        "cash_recorded": last["recorded_cash"], "cash_difference": last["cash_diff"],
        "orders": len(checks), "orders_found": sum(c["found"] for c in checks),
        "orders_matching": sum(bool(c["found"] and c["identity_match"]) for c in checks),
        "executions": sum(a["activity_type"] == "FILL" for a in activities),
        "untracked": [{"order_id": o["order_id"], "date": o["filled_at"][:10], "ticker": o["symbol"],
                       "side": o["side"], "qty": o["qty"], "price": o["filled_avg_price"],
                       "explanation": known_orders.KNOWN_UNTRACKED.get(o["order_id"])} for o in untracked],
    }
    problems = []
    if not last["positions_match"]:
        problems.append("holdings are not explained by the broker's fills: " + ", ".join(
            f"{t} should be {want:g}, is {got:g}" for t, (want, got) in last["position_diff"].items()))
    if _cash_is_unexplained(days):
        problems.append(f"cash differs from the replay by ${last['cash_diff']:,.2f}, and not for the first time")
    missing = [c["trade_id"] for c in checks if not c["found"]]
    if missing:
        problems.append(f"trades with no order at the broker: {missing}")
    for o in report["untracked"]:
        if not o["explanation"]:
            problems.append(f"order {o['order_id']} ({o['side']} {o['qty']:g} {o['ticker']}, {o['date']}) "
                            "is not in the trades table")
    return report, problems

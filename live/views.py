"""
What the API returns, built from the records. No broker, no market data, no writes.

Times leave here as UTC with a Z: the stored ones have no zone, and a browser would read
those as its own.
"""

import json
from functools import lru_cache

from analytics.reconciliation import norm_symbol, parse_ts
from live.health import NEW_YORK
from live.holds import ENTRY_HOLDS
from live.known_orders import KNOWN_UNTRACKED
from live.settings import DIVERGENCE_JSON
from live.snapshot_health import clean_series


def utc(stamp):
    return parse_ts(stamp).isoformat(timespec="seconds").replace("+00:00", "Z") if stamp else None


def account(db):
    """
    The account as last read by the scheduler, or the last good snapshot if it never was.
    """
    current = db.get_status("account")
    holds = [{"ticker": t, "reason": why} for t, why in sorted(ENTRY_HOLDS.items())]
    if current:
        return {**current["payload"], "as_of": utc(current["updated_at"]), "source": "broker", "holds": holds}
    kept, _ = clean_series(db.get_portfolio_history())
    if not kept:
        return {"value": None, "cash": None, "positions": [], "as_of": None, "source": None, "holds": holds}
    last = kept[-1]
    return {"value": last["portfolio_value"], "cash": last["cash"], "as_of": utc(last["timestamp"]),
            "source": "snapshot", "holds": holds,
            "positions": [{"ticker": t, "qty": q, "market_value": None, "price": None,
                           "entry_price": None, "unrealized": None}
                          for t, q in sorted(last["positions"].items())]}


def performance(db):
    """
    The live account since its first snapshot: one value per New York date.

    Readings that describe a state the account was not in are left out and named. They
    stay in the table.
    """
    kept, excluded = clean_series(db.get_portfolio_history())
    days = {}
    for s in kept:
        days[parse_ts(s["timestamp"]).astimezone(NEW_YORK).date().isoformat()] = float(s["portfolio_value"])
    curve = [{"date": d, "value": v} for d, v in sorted(days.items())]
    if not curve:
        return {"from": None, "to": None, "curve": [], "excluded_dates": []}
    peak, drawdown = curve[0]["value"], 0.0
    for p in curve:
        peak = max(peak, p["value"])
        drawdown = min(drawdown, p["value"] / peak - 1)
    return {
        "from": curve[0]["date"], "to": curve[-1]["date"],
        "start_value": curve[0]["value"], "end_value": curve[-1]["value"],
        "return_pct": (curve[-1]["value"] / curve[0]["value"] - 1) * 100,
        "max_drawdown_pct": drawdown * 100, "curve": curve,
        "excluded_dates": sorted({e["timestamp"][:10] for e in excluded}),
    }


def orders(db, limit):
    """
    Every order since the record starts, newest first: what the strategy decided, beside
    what the broker did. An order the strategy never recorded is listed too, and says why.
    """
    broker, _ = db.broker_records()
    trades = db.get_all_trades()
    at_broker = {o["id"]: o for o in broker}
    rows = []
    for t in trades:
        o = at_broker.get(t["order_id"], {})
        rows.append({
            "decided_at": utc(t["timestamp"]), "ticker": t["ticker"], "side": t["side"].upper(),
            "qty": t["qty"], "decision_price": t["price"], "fill_price": t["filled_avg_price"],
            "filled_at": utc(t["filled_at"] or o.get("filled_at")),
            "status": str(t["status"] or "").rsplit(".", 1)[-1].lower(),
            # Where each part of the row came from. None: written by the executor at the time.
            "row_source": t["record_source"], "fill_source": t["fill_source"],
            "price_source": t["price_source"], "note": None,
        })
    history = db.get_portfolio_history()
    start = parse_ts(history[0]["timestamp"]) if history else None
    recorded = {t["order_id"] for t in trades}
    for o in broker:
        if o["id"] in recorded or not o["created_at"] or not start or not o["filled_at"] \
                or parse_ts(o["filled_at"]) <= start:
            continue
        rows.append({
            "decided_at": utc(o["created_at"]), "ticker": norm_symbol(o["symbol"]), "side": o["side"].upper(),
            "qty": o["filled_qty"], "decision_price": None, "fill_price": o["filled_avg_price"],
            "filled_at": utc(o["filled_at"]), "status": o["status"], "row_source": "broker_only",
            "fill_source": "broker_sync", "price_source": None,
            "note": KNOWN_UNTRACKED.get(o["id"], "Not explained"),
        })
    rows.sort(key=lambda r: r["decided_at"], reverse=True)
    return {"total": len(rows), "orders": rows[:limit]}


def reconciliation(db):
    """The last daily account check, and the day it ran."""
    done = db.get_status("reconciliation")
    return {**done["payload"], "checked_at": utc(done["updated_at"])} if done else None


def runs(db, limit):
    return [{"session": r["session_date"], "trigger": r["trigger"], "status": r["status"],
             "started_at": utc(r["started_at"]), "finished_at": utc(r["finished_at"]),
             "problems": r["problems"]} for r in db.get_runs(limit)]


@lru_cache(maxsize=1)
def divergence():
    """The published study, as scripts/divergence_study.py wrote it. Changes only with a deploy."""
    with open(DIVERGENCE_JSON) as f:
        return json.load(f)

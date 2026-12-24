"""
Rebuild the paper account from broker records and check it against what Railway recorded.

Railway's trades table is the application's record of what it *meant* to do. Alpaca's
order history and account activities are the record of what actually happened. This
module replays Alpaca's individual fills, dividends and fees forward from the first
recorded snapshot and compares the result with every day's final snapshot.

Everything here is pure: it takes already-fetched JSON (see scripts/reconcile_history.py)
and returns plain dicts, so a run is reproducible from a frozen export.
"""

from collections import defaultdict
from datetime import datetime, timezone

QTY_TOL = 1e-6
PRICE_TOL = 0.01

# Activity types that move cash but are not fills. NC (name/CUSIP change) carries
# net_amount 0 and changes no quantity, so it is deliberately absent.
CASH_ACTIVITY_TYPES = {"DIV", "DIVCGL", "DIVCGS", "DIVNRA", "DIVROC", "DIVTXEX",
                       "FEE", "INT", "JNLC", "JNLS", "CSD", "CSW", "PTC", "REORG"}


def parse_ts(value):
    """ISO timestamp -> aware UTC datetime. Railway writes naive UTC timestamps."""
    s = str(value).replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def norm_symbol(sym):
    """Alpaca and Railway both use BRK.B, but guard against BRK/B and BRK-B."""
    return str(sym).upper().replace("/", ".").replace("-", ".")


def norm_side(side):
    return str(side).lower().rsplit(".", 1)[-1]


def clean_positions(positions):
    return {norm_symbol(k): float(v) for k, v in (positions or {}).items()
            if abs(float(v)) > QTY_TOL}


def positions_equal(a, b):
    a, b = clean_positions(a), clean_positions(b)
    return a.keys() == b.keys() and all(abs(a[k] - b[k]) <= QTY_TOL for k in a)


def position_diff(expected, actual):
    """{symbol: (replayed, recorded)} for every symbol that disagrees."""
    e, a = clean_positions(expected), clean_positions(actual)
    return {s: (e.get(s, 0.0), a.get(s, 0.0)) for s in sorted(e.keys() | a.keys())
            if abs(e.get(s, 0.0) - a.get(s, 0.0)) > QTY_TOL}


# --------------------------------------------------------------------------- events

def fill_events(activities):
    """FILL activities -> events. One event per execution, partial fills included."""
    events = []
    for a in activities:
        if a.get("activity_type") != "FILL":
            continue
        qty = float(a["qty"])
        price = float(a["price"])
        sign = 1.0 if norm_side(a["side"]) == "buy" else -1.0
        events.append({
            "time": parse_ts(a["transaction_time"]),
            "kind": "fill",
            "symbol": norm_symbol(a["symbol"]),
            "qty": sign * qty,
            "cash": -sign * qty * price,
            "price": price,
            "order_id": a["order_id"],
            "id": a["id"],
        })
    return events


def cash_events(activities):
    """Dividends, fees and transfers. Effective at created_at (they carry no transaction_time)."""
    events = []
    for a in activities:
        t = a.get("activity_type")
        if t not in CASH_ACTIVITY_TYPES:
            continue
        when = a.get("created_at") or f"{a['date']}T00:00:00Z"
        events.append({
            "time": parse_ts(when),
            "kind": "cash",
            "type": t,
            "cash": float(a["net_amount"]),
            "id": a["id"],
        })
    return events


# --------------------------------------------------------------------------- replay

def replay(snapshots, events):
    """
    Start from the first snapshot's cash and positions, apply every event after it in
    time order, and record the replayed state at each later snapshot.

    Returns a list of {snapshot, positions, cash} aligned with snapshots (sorted).
    """
    snaps = sorted(snapshots, key=lambda s: parse_ts(s["timestamp"]))
    if not snaps:
        return []
    start = parse_ts(snaps[0]["timestamp"])
    evs = sorted((e for e in events if e["time"] > start), key=lambda e: (e["time"], e["id"]))

    positions = defaultdict(float, clean_positions(snaps[0]["positions"]))
    cash = float(snaps[0]["cash"])
    out, i = [], 0
    for snap in snaps:
        t = parse_ts(snap["timestamp"])
        while i < len(evs) and evs[i]["time"] <= t:
            e = evs[i]
            if e["kind"] == "fill":
                positions[e["symbol"]] += e["qty"]
            cash += e["cash"]
            i += 1
        out.append({"snapshot": snap, "positions": clean_positions(positions), "cash": cash})
    return out


def daily_comparison(replayed):
    """Keep the last snapshot of each UTC date and compare replayed vs recorded."""
    last = {}
    for r in replayed:
        last[parse_ts(r["snapshot"]["timestamp"]).date().isoformat()] = r
    rows = []
    for date in sorted(last):
        r = last[date]
        snap = r["snapshot"]
        rows.append({
            "date": date,
            "timestamp": snap["timestamp"],
            "positions_match": positions_equal(r["positions"], snap["positions"]),
            "position_diff": position_diff(r["positions"], snap["positions"]),
            "replayed_cash": round(r["cash"], 2),
            "recorded_cash": float(snap["cash"]),
            "cash_diff": round(r["cash"] - float(snap["cash"]), 2),
        })
    return rows


# --------------------------------------------------------------------------- orders

def order_checks(railway_trades, alpaca_orders, activities):
    """
    Check each Railway trade against its Alpaca order, and the order's average price
    against the VWAP of its individual fill activities.
    """
    orders = {str(o["id"]): o for o in alpaca_orders}
    fills_by_order = defaultdict(list)
    for e in fill_events(activities):
        fills_by_order[e["order_id"]].append(e)

    rows = []
    for t in railway_trades:
        oid = t.get("order_id")
        o = orders.get(oid)
        row = {"trade_id": t["id"], "order_id": oid, "ticker": t["ticker"], "side": t["side"],
               "qty": float(t["qty"]), "reference_price": t.get("price"),
               "stored_fill": t.get("filled_avg_price"), "found": o is not None}
        if o is not None:
            fills = fills_by_order.get(oid, [])
            fqty = sum(abs(f["qty"]) for f in fills)
            vwap = (sum(abs(f["qty"]) * f["price"] for f in fills) / fqty) if fqty else None
            avg = float(o["filled_avg_price"]) if o.get("filled_avg_price") is not None else None
            row.update({
                "status": norm_side(o["status"]),
                "alpaca_fill": avg,
                "filled_qty": float(o.get("filled_qty") or 0),
                "filled_at": o.get("filled_at"),
                "n_executions": len(fills),
                "execution_vwap": vwap,
                "identity_match": (norm_symbol(o["symbol"]) == norm_symbol(t["ticker"])
                                   and norm_side(o["side"]) == t["side"].lower()
                                   and abs(float(o["qty"] or 0) - float(t["qty"])) <= QTY_TOL),
                "filled_qty_match": abs(float(o.get("filled_qty") or 0) - float(t["qty"])) <= QTY_TOL,
                "vwap_match": (vwap is not None and avg is not None
                               and abs(vwap - avg) <= PRICE_TOL),
                "stored_fill_match": (None if t.get("filled_avg_price") is None or avg is None
                                      else abs(float(t["filled_avg_price"]) - avg) <= PRICE_TOL),
            })
        rows.append(row)
    return rows


def untracked_orders(railway_trades, alpaca_orders, since):
    """Filled Alpaca orders after `since` with no row in Railway's trades table."""
    tracked = {t.get("order_id") for t in railway_trades}
    out = []
    for o in alpaca_orders:
        if str(o["id"]) in tracked or not o.get("filled_at"):
            continue
        if float(o.get("filled_qty") or 0) <= 0 or parse_ts(o["filled_at"]) <= since:
            continue
        out.append({"order_id": str(o["id"]), "client_order_id": o.get("client_order_id"),
                    "submitted_at": o.get("submitted_at"), "filled_at": o["filled_at"],
                    "symbol": norm_symbol(o["symbol"]), "side": norm_side(o["side"]),
                    "qty": float(o["filled_qty"]),
                    "filled_avg_price": float(o["filled_avg_price"])})
    return sorted(out, key=lambda r: r["filled_at"])


# --------------------------------------------------------------------------- summary

def reconcile(railway_trades, snapshots, alpaca_orders, activities):
    """Run every check and return one JSON-serialisable report."""
    snaps = sorted(snapshots, key=lambda s: parse_ts(s["timestamp"]))
    start = parse_ts(snaps[0]["timestamp"])
    tracked = {t.get("order_id") for t in railway_trades}

    fills = fill_events(activities)
    cash = cash_events(activities)
    after = [e for e in cash if e["time"] > start]

    replays = {
        "railway_orders_only": daily_comparison(
            replay(snaps, [f for f in fills if f["order_id"] in tracked] + cash)),
        "all_alpaca_executions": daily_comparison(replay(snaps, fills + cash)),
        "all_executions_no_cash_activity": daily_comparison(replay(snaps, fills)),
    }
    checks = order_checks(railway_trades, alpaca_orders, activities)
    found = [c for c in checks if c["found"]]

    return {
        "window": {"first_snapshot": snaps[0]["timestamp"], "last_snapshot": snaps[-1]["timestamp"],
                   "snapshots": len(snaps), "dates": len(replays["all_alpaca_executions"])},
        "orders": {
            "railway_orders": len(checks),
            "found_in_alpaca": len(found),
            "filled": sum(c["status"] == "filled" for c in found),
            "identity_match": sum(c["identity_match"] for c in found),
            "filled_qty_match": sum(c["filled_qty_match"] for c in found),
            "vwap_match": sum(c["vwap_match"] for c in found),
            "stored_fills": sum(c["stored_fill"] is not None for c in checks),
            "stored_fills_correct": sum(c["stored_fill_match"] is True for c in found),
            "missing_fills_recoverable": sum(c["stored_fill"] is None and c.get("alpaca_fill") is not None
                                             for c in found),
            "missing_fills": sum(c["stored_fill"] is None for c in checks),
            "missing_reference_price": [c["trade_id"] for c in checks if not c["reference_price"]],
            "executions_for_tracked_orders": sum(c.get("n_executions", 0) for c in found),
        },
        "untracked_orders": untracked_orders(railway_trades, alpaca_orders, start),
        "cash_activity_after_start": {
            t: round(sum(e["cash"] for e in after if e["type"] == t), 2)
            for t in sorted({e["type"] for e in after})
        },
        "replays": {
            name: {"dates": len(rows), "positions_matched": sum(r["positions_match"] for r in rows),
                   "mismatched_dates": [r for r in rows if not r["positions_match"]],
                   "final": rows[-1] if rows else None}
            for name, rows in replays.items()
        },
        "order_checks": checks,
    }

"""
Shadow test: run today's decision code over every decision production ever logged.

For each row in the exported execution_logs this rebuilds what the executor could see
at that moment (signal, position, orders still open at the broker, last snapshot),
asks trading/decision.py and live/position_guard.py what they would do, and lists
every disagreement with what was done. Reads an export; touches nothing.

    python -m scripts.replay_decisions [data/private/history-...]
"""

import sys
from collections import Counter

from analytics.reconciliation import norm_side, norm_symbol, parse_ts
from live.holds import entry_hold
from live.position_guard import vanished
from scripts.reconcile_history import latest_export, load_export
from trading.decision import decide


def replay(logs, orders, snapshots):
    """[{time, ticker, signal, position, did, would, reason}] for each decision."""
    orders = [{"symbol": norm_symbol(o["symbol"]), "side": norm_side(o["side"]),
               "created": parse_ts(o["created_at"]), "qty": float(o["filled_qty"] or 0),
               "filled": parse_ts(o["filled_at"]) if o.get("filled_at") else None}
              for o in orders]
    snapshots = sorted(({"time": parse_ts(s["timestamp"]), "positions": s["positions"] or {}}
                        for s in snapshots), key=lambda s: s["time"])
    out = []
    for log in sorted(logs, key=lambda r: r["timestamp"]):
        if str(log["signal"]) not in ("0", "1"):
            continue
        now, ticker = parse_ts(log["timestamp"]), norm_symbol(log["ticker"])
        position = float((log["details"] or {}).get("current_position") or 0)
        # The order this very decision placed was created within a second of the log.
        working = {o["side"] for o in orders if o["symbol"] == ticker
                   and (now - o["created"]).total_seconds() > 5
                   and (o["filled"] is None or o["filled"] > now)}
        before = [s for s in snapshots if s["time"].date() < now.date()]
        fills = sorted((o["filled"], o["qty"] if o["side"] == "buy" else -o["qty"]) for o in orders
                       if o["symbol"] == ticker and o["filled"] and before
                       and before[-1]["time"] < o["filled"] <= now)
        held_before = {s: q for s, q in (before[-1]["positions"] if before else {}).items()
                       if norm_symbol(s) == ticker}
        if vanished(held_before, {ticker: position}, [(ticker, q) for _, q in fills]):
            would, reason = "NO_TRADE", "position_read_inconsistent"
        else:
            would, reason = decide(int(log["signal"]), position, "buy" in working,
                                   "sell" in working, entry_hold(ticker))
        out.append({"time": log["timestamp"][:19], "ticker": ticker, "signal": log["signal"],
                    "position": position, "did": log["action"], "did_reason": log["reason"],
                    "would": would, "reason": reason})
    return out


def main(argv):
    _, data = load_export(argv[0] if argv else latest_export())
    rows = replay(data["railway_execution_logs.json"], data["alpaca_orders.json"],
                  data["railway_snapshots.json"])
    differ = [r for r in rows if r["did"] != r["would"]]
    print(f"{len(rows)} decisions replayed, {len(rows) - len(differ)} the same, {len(differ)} different")
    for r in differ:
        print(f"  {r['time']}  {r['ticker']:<6} signal {r['signal']} holding {r['position']:g}: "
              f"did {r['did']} ({r['did_reason']}), now {r['would']} ({r['reason']})")
    print("Reasons now given for not entering:")
    for k, n in Counter(r["reason"] for r in rows if r["would"] == "NO_TRADE").most_common():
        print(f"  {k:<28}{n}")


if __name__ == "__main__":
    main(sys.argv[1:])

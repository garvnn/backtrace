"""
Freeze the historical record, then reconcile it offline.

    python -m scripts.reconcile_history export            # read-only: Railway API + Alpaca
    python -m scripts.reconcile_history reconcile [DIR]   # offline, no network, no writes

`export` makes GET requests only. It writes a timestamped folder under data/private/
(gitignored: Alpaca's data terms forbid redistribution) holding the raw JSON and a
manifest of SHA-256 hashes, and marks every file read-only.

`reconcile` reads one export (the newest if DIR is omitted), refuses to run if any file
no longer matches its hash, and prints the report. It changes nothing anywhere; the
optional --json path is the only file it writes.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE_DIR = os.path.join(ROOT, "data", "private")
DEFAULT_API = os.getenv("BACKTRACE_API_URL", "https://backtrace-production.up.railway.app")
FILES = ("railway_trades.json", "railway_snapshots.json", "alpaca_orders.json",
         "alpaca_activities.json")
# Added later; older exports lack it, and only sync-plan needs it.
OPTIONAL_FILES = ("railway_execution_logs.json",)


# --------------------------------------------------------------------------- export

def _get_json(url):
    req = urllib.request.Request(url, headers={"Accept": "application/json",
                                               "User-Agent": "backtrace-reconcile"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def _alpaca_client():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, "live", ".env"))
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        sys.exit("ALPACA_API_KEY / ALPACA_SECRET_KEY not set (live/.env).")
    from alpaca.trading.client import TradingClient
    return TradingClient(key, secret, paper=True)


def fetch_execution_logs(api_url, trades):
    """
    All decision logs. The endpoint caps a request at 1,000 rows, so ask per ticker:
    one ticker gets one row per run, which keeps each request well under the cap.
    """
    from live.scheduler import TOP_10_SPY
    tickers = sorted(set(TOP_10_SPY) | {t["ticker"] for t in trades})
    logs = {}
    for ticker in tickers:
        rows = _get_json(f"{api_url}/execution-logs?ticker={ticker}&limit=1000")["execution_logs"]
        if len(rows) >= 1000:
            sys.exit(f"{ticker}: 1,000 decision logs returned, the endpoint cap; history is cut off.")
        logs.update({r["id"]: r for r in rows})
    return sorted(logs.values(), key=lambda r: r["id"])


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def export(api_url, since):
    fetched_at = datetime.now(timezone.utc)
    print(f"Railway: {api_url}")
    trades = _get_json(f"{api_url}/trades")["trades"]
    snapshots = _get_json(f"{api_url}/portfolio-history")["history"]
    logs = fetch_execution_logs(api_url, trades)
    print(f"  {len(trades)} trades, {len(snapshots)} snapshots, {len(logs)} decision logs")

    from live.broker_sync import fetch_activities, fetch_orders
    client = _alpaca_client()
    orders = fetch_orders(client, since)
    activities = fetch_activities(client, since)
    print(f"Alpaca (since {since.date()}): {len(orders)} orders, {len(activities)} activities")

    out = os.path.join(PRIVATE_DIR, f"history-{fetched_at.strftime('%Y%m%dT%H%M%SZ')}")
    os.makedirs(out)
    payloads = dict(zip(FILES + OPTIONAL_FILES, (trades, snapshots, orders, activities, logs)))
    manifest = {"fetched_at": fetched_at.isoformat(), "railway_api": api_url,
                "alpaca_since": since.isoformat(), "files": {}}
    for name, data in payloads.items():
        path = os.path.join(out, name)
        with open(path, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        manifest["files"][name] = {"sha256": _sha256(path), "records": len(data)}
    mpath = os.path.join(out, "manifest.json")
    with open(mpath, "w") as f:
        json.dump(manifest, f, indent=2)
    for name in (*payloads, "manifest.json"):
        os.chmod(os.path.join(out, name), stat.S_IRUSR | stat.S_IRGRP)
    print(f"Wrote {out} (read-only)")
    return out


# --------------------------------------------------------------------------- reconcile

def load_export(path):
    with open(os.path.join(path, "manifest.json")) as f:
        manifest = json.load(f)
    data = {}
    for name in FILES + tuple(n for n in OPTIONAL_FILES if n in manifest["files"]):
        fpath = os.path.join(path, name)
        if _sha256(fpath) != manifest["files"][name]["sha256"]:
            sys.exit(f"{name} does not match its manifest hash; the export was modified.")
        with open(fpath) as f:
            data[name] = json.load(f)
    return manifest, data


def latest_export():
    if not os.path.isdir(PRIVATE_DIR):
        return None
    dirs = sorted(d for d in os.listdir(PRIVATE_DIR) if d.startswith("history-"))
    return os.path.join(PRIVATE_DIR, dirs[-1]) if dirs else None


def print_report(manifest, r):
    w, o = r["window"], r["orders"]
    print(f"Export fetched {manifest['fetched_at']}")
    print(f"Window: {w['first_snapshot']} -> {w['last_snapshot']}  "
          f"({w['snapshots']} snapshots, {w['dates']} dates)\n")

    n = o["railway_orders"]
    print("ORDERS (Railway trades table vs Alpaca)")
    for label, key in [("found in Alpaca", "found_in_alpaca"), ("filled", "filled"),
                       ("ticker/side/qty match", "identity_match"),
                       ("filled qty match", "filled_qty_match"),
                       ("avg price = VWAP of executions (±$0.01)", "vwap_match")]:
        print(f"  {label:<42} {o[key]}/{n}")
    print(f"  {'stored fill prices correct':<42} {o['stored_fills_correct']}/{o['stored_fills']}")
    print(f"  {'missing fill prices recoverable':<42} "
          f"{o['missing_fills_recoverable']}/{o['missing_fills']}")
    print(f"  {'executions behind tracked orders':<42} {o['executions_for_tracked_orders']}")
    print(f"  {'trades with no reference price':<42} {len(o['missing_reference_price'])}\n")

    u = r["untracked_orders"]
    print(f"UNTRACKED: {len(u)} filled Alpaca orders after the first snapshot with no Railway row")
    for x in u:
        print(f"  {x['filled_at'][:19]}  {x['side']:<4} {x['qty']:>6g} {x['symbol']:<6} "
              f"@ {x['filled_avg_price']:.4f}  client_order_id={x['client_order_id']}")
    print()

    print("CASH ACTIVITY AFTER FIRST SNAPSHOT")
    for t, amt in r["cash_activity_after_start"].items():
        print(f"  {t:<6} {amt:+.2f}")
    print()

    print("PORTFOLIO REPLAY (last snapshot per date)")
    for name, rep in r["replays"].items():
        f = rep["final"]
        print(f"  {name:<34} positions {rep['positions_matched']}/{rep['dates']}   "
              f"final cash {f['replayed_cash']:.2f} vs {f['recorded_cash']:.2f} "
              f"(diff {f['cash_diff']:+.2f})")
    for row in r["replays"]["all_alpaca_executions"]["mismatched_dates"]:
        print(f"    mismatch {row['date']} ({row['timestamp']}):")
        for sym, (rep, rec) in row["position_diff"].items():
            print(f"      {sym:<6} replayed {rep:g}, recorded {rec:g}")
    final = r["replays"]["all_alpaca_executions"]["final"]
    print(f"\n  final positions match: {final['positions_match']}")


# --------------------------------------------------------------------------- sync dry run

def build_scratch_db(data, path):
    """A copy of production rebuilt from an export: same trade ids, same decision logs."""
    from live.database import Database
    if os.path.exists(path):
        os.remove(path)
    Database(path)
    conn = sqlite3.connect(path)
    for t in data["railway_trades.json"]:
        conn.execute(
            "INSERT INTO trades (id, timestamp, strategy, ticker, side, qty, price, order_id, status, "
            "params, filled_qty, filled_avg_price, reconciled_at, client_order_id, fill_model) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (t["id"], t["timestamp"], t["strategy"], t["ticker"], t["side"], t["qty"], t["price"],
             t["order_id"], t["status"], json.dumps(t["params"]) if t["params"] else None,
             t["filled_qty"], t["filled_avg_price"], t["reconciled_at"], t["client_order_id"],
             t["fill_model"]))
    for log in data["railway_execution_logs.json"]:
        conn.execute(
            "INSERT INTO execution_logs (id, timestamp, strategy, ticker, signal, action, reason, "
            "details_json) VALUES (?,?,?,?,?,?,?,?)",
            (log["id"], log["timestamp"], log["strategy"], log["ticker"], log["signal"],
             log["action"], log["reason"], json.dumps(log["details"])))
    conn.commit()
    conn.close()


def sync_plan(path, scratch):
    from live.broker_sync import (apply_sync, hold_signal_changing_restores, plan_counts,
                                  plan_sync, read_state)
    manifest, data = load_export(path)
    if "railway_execution_logs.json" not in data:
        sys.exit("This export has no decision logs. Run export again.")
    build_scratch_db(data, scratch)
    orders, acts = data["alpaca_orders.json"], data["alpaca_activities.json"]

    trades, logs, known = read_state(scratch)
    plan = plan_sync(trades, logs, known, orders, acts)
    print(f"DRY RUN against a copy of production from the export fetched {manifest['fetched_at']}")
    print(f"Copy: {scratch}\n")
    print("Mirror rows to insert:", {k: v for k, v in plan_counts(plan).items()
                                     if k.startswith("broker")})

    full = [f for f in plan["fills"] if "filled_avg_price" in f]
    print(f"\nFILL PRICES to fill in: {len(full)}  (plus filled_at on "
          f"{sum(1 for f in plan['fills'] if 'filled_at' in f)} trades)")
    for f in full:
        print(f"  trade {f['trade_id']:>3}  {f['side']:<4} {f['ticker']:<6} "
              f"{f['filled_qty']:>6g} @ {f['filled_avg_price']:.4f}")

    print(f"\nREFERENCE PRICES recovered from decision logs: {len(plan['reference_prices'])}")
    for r in plan["reference_prices"]:
        print(f"  trade {r['trade_id']:>3}  {r['side']:<4} {r['ticker']:<6} price {r['price']:.2f}"
              f"  (log {r['log_id']})")
    still = [t for t in trades if t["price"] is None
             and t["id"] not in {r["trade_id"] for r in plan["reference_prices"]}]
    print(f"  still missing after recovery: {len(still)}"
          + (f" (trade ids {[t['id'] for t in still]})" if still else ""))

    print(f"\nRESTORED trades (broker order + the decision that placed it): {len(plan['restores'])}")
    for r in plan["restores"]:
        print(f"  {r['timestamp'][:19]}  {r['side']:<4} {r['ticker']:<6} {r['qty']:>4g} "
              f"ref {r['price']}  fill {r['filled_avg_price']:.4f}  (log {r['log_id']})")

    applied, held = hold_signal_changing_restores(trades, plan)
    print(f"\nHELD (would change the executor's last executed signal; the daily job skips these):")
    for r in held or [None]:
        print("  none" if r is None else
              f"  {r['timestamp'][:19]}  {r['side']:<4} {r['ticker']}  order {r['order_id']}")

    apply_sync(scratch, applied)
    trades2, logs2, known2 = read_state(scratch)
    again = plan_sync(trades2, logs2, known2, orders, acts)
    left = {k: v for k, v in plan_counts(again).items() if v}
    print(f"IDEMPOTENT: second plan after applying: {left or 'empty'}"
          + (" (only the held restores)" if left == {"restores": len(held)} and held else ""))

    from analytics.reconciliation import parse_ts
    conn = sqlite3.connect(scratch)
    tracked = {r[0] for r in conn.execute("SELECT order_id FROM trades")}
    first = parse_ts(data["railway_snapshots.json"][0]["timestamp"])
    untracked = [u for u in conn.execute(
        "SELECT order_id, filled_at, side, filled_qty, symbol FROM broker_orders "
        "WHERE status='filled' ORDER BY filled_at")
        if u[0] not in tracked and parse_ts(u[1]) > first]
    n_missing = conn.execute("SELECT COUNT(*) FROM trades WHERE filled_avg_price IS NULL").fetchone()[0]
    conn.close()
    print(f"\nAFTER: {len(tracked)} trades, {n_missing} without a fill price; "
          f"{len(untracked)} filled broker orders after the first snapshot with no trades row:")
    for u in untracked:
        print(f"  {u[1][:19]}  {u[2]:<4} {u[3]:>4g} {u[4]}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="freeze Railway + Alpaca records (GET only)")
    e.add_argument("--api-url", default=DEFAULT_API)
    e.add_argument("--since", default="2026-01-01", help="Alpaca history start (YYYY-MM-DD)")
    rc = sub.add_parser("reconcile", help="offline reconciliation of one export")
    rc.add_argument("export_dir", nargs="?")
    rc.add_argument("--json", help="also write the full report here")
    sp = sub.add_parser("sync-plan", help="dry-run live/broker_sync.py against a copy of production")
    sp.add_argument("export_dir", nargs="?")
    sp.add_argument("--scratch", default=os.path.join(PRIVATE_DIR, "sync-dry-run.db"))
    args = p.parse_args()

    if args.cmd == "sync-plan":
        path = args.export_dir or latest_export()
        if not path:
            sys.exit("No export found. Run: python -m scripts.reconcile_history export")
        sync_plan(path, args.scratch)
        return

    if args.cmd == "export":
        since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
        export(args.api_url.rstrip("/"), since)
        return

    from analytics.reconciliation import reconcile
    path = args.export_dir or latest_export()
    if not path:
        sys.exit("No export found. Run: python -m scripts.reconcile_history export")
    manifest, d = load_export(path)
    report = reconcile(d["railway_trades.json"], d["railway_snapshots.json"],
                       d["alpaca_orders.json"], d["alpaca_activities.json"])
    print_report(manifest, report)
    if args.json:
        with open(args.json, "w") as f:
            json.dump(report, f, indent=1, default=str)
        print(f"\nFull report: {args.json}")


if __name__ == "__main__":
    main()

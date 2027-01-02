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
import stat
import sys
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRIVATE_DIR = os.path.join(ROOT, "data", "private")
DEFAULT_API = os.getenv("BACKTRACE_API_URL", "https://backtrace-production.up.railway.app")
FILES = ("railway_trades.json", "railway_snapshots.json", "alpaca_orders.json",
         "alpaca_activities.json")
# Added later; older exports lack it. scripts/rehearse_deploy.py and the study need it.
OPTIONAL_FILES = ("railway_execution_logs.json",)


# --------------------------------------------------------------------------- export

def _get_json(url):
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        sys.exit(f"Not an https address: {url}")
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
    payloads = dict(zip(FILES + OPTIONAL_FILES, (trades, snapshots, orders, activities, logs), strict=True))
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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="freeze Railway + Alpaca records (GET only)")
    e.add_argument("--api-url", default=DEFAULT_API)
    e.add_argument("--since", default="2026-01-01", help="Alpaca history start (YYYY-MM-DD)")
    rc = sub.add_parser("reconcile", help="offline reconciliation of one export")
    rc.add_argument("export_dir", nargs="?")
    rc.add_argument("--json", help="also write the full report here")
    args = p.parse_args()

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

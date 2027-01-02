"""
Measure and explain the gap between the live paper account and its backtest.

    python -m scripts.divergence_study fetch          # market data -> data/private/, GET only
    python -m scripts.divergence_study run [--json F] # offline, from frozen inputs

`run` needs an account export (scripts/reconcile_history.py export) and a market
export from `fetch`. It uses the newest of each, checks both against their SHA-256
manifests, and is deterministic: the same inputs give the same numbers.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timezone

import pandas as pd

from analytics.portfolio_divergence import LABELS, build_markets, live_days, live_orders, signal_agreement, study
from live.scheduler import TOP_10_SPY
from scripts.reconcile_history import PRIVATE_DIR, ROOT, latest_export, load_export

#: 120 sessions of lookback before the first run, with room to spare.
HISTORY_FROM = "2025-03-01"
WINDOWS = (
    ("full", "Full record", date(2026, 3, 17)),
    # Deterministic client order IDs began with this evening's run, so from here the
    # code itself rules out an unrecorded duplicate.
    ("guarded", "Since order IDs became deterministic", date(2026, 9, 17)),
)


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def fetch(until):
    import yfinance as yf
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from dotenv import load_dotenv

    from data.symbols import to_yahoo
    load_dotenv(os.path.join(ROOT, "live", ".env"))
    client = StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])
    tickers, rows, dividends = TOP_10_SPY + ["SPY"], [], []
    end = datetime.combine(until, datetime.max.time(), timezone.utc)
    for feed in ("sip", "iex"):
        for kind, adjust in (("raw", Adjustment.RAW), ("adjusted", Adjustment.ALL)):
            bars = client.get_stock_bars(StockBarsRequest(
                symbol_or_symbols=tickers, timeframe=TimeFrame.Day, adjustment=adjust,
                start=datetime.fromisoformat(HISTORY_FROM).replace(tzinfo=timezone.utc),
                end=end, feed=DataFeed(feed))).df.reset_index()
            bars["date"] = bars["timestamp"].dt.tz_convert("America/New_York").dt.date
            rows.append(bars[["symbol", "date", "open", "close"]].assign(source=feed, kind=kind))
    for ticker in tickers:
        for kind in ("raw", "adjusted"):
            df = yf.download(to_yahoo(ticker), start=HISTORY_FROM, end=str(until + pd.Timedelta(days=1)),
                             progress=False, auto_adjust=kind == "adjusted", actions=True)
            if df.empty:
                sys.exit(f"Yahoo returned nothing for {ticker}; not saving a partial set.")
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            out = df.reset_index().rename(columns={"Date": "date", "Open": "open", "Close": "close"})
            rows.append(out[["date", "open", "close"]].assign(
                symbol=ticker, source="yahoo", kind=kind, date=out["date"].dt.date))
            if kind == "raw":
                paid = out[out["Dividends"] > 0]
                dividends.append(paid[["date"]].assign(
                    symbol=ticker, amount=paid["Dividends"], date=paid["date"].dt.date))
                if (out["Stock Splits"] > 0).any():
                    sys.exit(f"{ticker} split in this period; the engine does not model splits.")
    out = os.path.join(PRIVATE_DIR, f"market-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
    os.makedirs(out)
    tables = {"prices.csv": pd.concat(rows), "dividends.csv": pd.concat(dividends)}
    files = {}
    for name, table in tables.items():
        path = os.path.join(out, name)
        table.to_csv(path, index=False)
        os.chmod(path, 0o440)
        files[name] = {"sha256": _sha256(path), "records": len(table)}
    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump({"fetched_at": datetime.now(timezone.utc).isoformat(), "files": files}, f, indent=2)
    print(f"Wrote {out}")


def load_market(path):
    """({(source, kind): {"open", "close"}}, dividends frame), after checking hashes."""
    with open(os.path.join(path, "manifest.json")) as f:
        manifest = json.load(f)
    for name, meta in manifest["files"].items():
        if _sha256(os.path.join(path, name)) != meta["sha256"]:
            sys.exit(f"{name} does not match its manifest hash; the market export was modified.")
    table = pd.read_csv(os.path.join(path, "prices.csv"), parse_dates=["date"])
    prices = {key: {f: group.pivot(index="date", columns="symbol", values=f) for f in ("open", "close")}
              for key, group in table.groupby(["source", "kind"])}
    paid = pd.read_csv(os.path.join(path, "dividends.csv"), parse_dates=["date"])
    return prices, paid.pivot(index="date", columns="symbol", values="amount"), manifest


def latest_market():
    dirs = sorted(d for d in os.listdir(PRIVATE_DIR) if d.startswith("market-")) \
        if os.path.isdir(PRIVATE_DIR) else []
    return os.path.join(PRIVATE_DIR, dirs[-1]) if dirs else None


def run(account_dir, market_dir):
    from engine.fingerprint import backtest_fingerprint
    from strategies.momentum import MomentumStrategy

    account_manifest, account = load_export(account_dir)
    prices, dividends, market_manifest = load_market(market_dir)
    tracked = {t["order_id"] for t in account["railway_trades.json"]}
    orders = live_orders(account["alpaca_orders.json"], tracked)
    base, live = build_markets(prices, dividends, MomentumStrategy(), TOP_10_SPY)
    days, excluded = live_days(account["railway_snapshots.json"], base.opens.index)
    same, compared, wrong = signal_agreement(account["railway_execution_logs.json"], live.signals)
    spy = prices["yahoo", "adjusted"]["close"]["SPY"]

    windows = []
    for key, label, start in WINDOWS:
        result, path = study(label, start, base, live, days, orders, account["alpaca_activities.json"])
        result["key"] = key
        result["spy_return_pct"] = float(spy[result["end"]] / spy[result["start"]] - 1) * 100
        result["paths"] = daily_paths(path, spy)
        windows.append(result)
    return {
        "inputs": {"account_export": account_manifest["fetched_at"],
                   "market_export": market_manifest["fetched_at"],
                   "code_fingerprint": backtest_fingerprint()},
        "signal_check": {"matching": same, "compared": compared, "mismatches": wrong},
        "excluded_snapshot_dates": sorted({e["timestamp"][:10] for e in excluded}),
        "labels": LABELS,
        "windows": windows,
    }


def daily_paths(path, spy):
    """
    The series behind the charts. Returns since the start, in percent, rather than prices:
    the vendors' terms do not allow republishing those.
    """
    def returns(series):
        return [round(float(x), 3) for x in (series / series.iloc[0] - 1) * 100]

    parts = [c for c in path if c in LABELS]
    return {"dates": [str(d.date()) for d in path.index],
            "live_pct": returns(path["live"]), "backtest_pct": returns(path["backtest"]),
            "spy_pct": returns(spy.reindex(path.index)),
            "gap_bp": [round(float(x), 1) for x in path["gap_bp"]],
            "tracking_error_30_pct": [None if pd.isna(x) else round(float(x), 2)
                                      for x in path["tracking_error_30"]],
            "parts_bp": {c: [round(float(x), 1) for x in path[c]] for c in parts}}


def compact(report):
    """Indented JSON, but with each list of numbers on one line."""
    text = json.dumps(report, indent=1)
    def one_line(match):
        return re.sub(r"\s*\n\s*", " ", match.group()).replace("[ ", "[").replace(" ]", "]")
    return re.sub(r"\[[^\[\]{}]*\]", one_line, text)


def show(report):
    s = report["signal_check"]
    print(f"Recomputed signals match live's log: {s['matching']}/{s['compared']}")
    for w in s["mismatches"]:
        print(f"  {w['date']} {w['ticker']}: live logged {w['logged']}")
    for w in report["windows"]:
        g, m, f = w["gap"], w["order_match"], w["fills"]
        print(f"\n{w['window'].upper()}  {w['start']} to {w['end']}  ({w['sessions_compared']} sessions)")
        for who in ("live", "backtest"):
            x = w[who]
            print(f"  {who:<9} return {x['return_pct']:+.2f}%  drawdown {x['max_drawdown_pct']:.2f}%  "
                  f"volatility {x['volatility_pct']:.1f}%")
        print(f"  SPY       return {w['spy_return_pct']:+.2f}%")
        print(f"  gap {g['bp']:+.0f} bp (${g['dollars']:+,.0f}), 95% CI {g['ci95_bp'][0]:+.0f} to "
              f"{g['ci95_bp'][1]:+.0f}; by block length {g['ci95_bp_by_block']}")
        print(f"  tracking error {w['tracking_error_pct']:.2f}%  correlation {w['daily_return_correlation']:.3f}")
        print(f"  orders reproduced {m['matched']}/{m['live']} "
              f"({m['from_rules']} purely from the rules); backtest alone places {w['backtest_orders']}")
        for d in m["differences"]:
            print(f"    {d['date']} {d['side']} {d['ticker']}: simulated {d['simulated']:g}, live {d['live']:g}")
        print(f"  fills: {f['fills']}, mean {f['mean_bp']:+.1f} bp vs open "
              f"(95% CI {f['mean_ci95_bp'][0]:+.1f} to {f['mean_ci95_bp'][1]:+.1f}), "
              f"median {f['median_bp']:+.1f}, {f['median_minutes_after_open']:.1f} min after the open")
        for p in sorted(w["parts"], key=lambda p: -abs(p["bp"])):
            order = f"  order {p['order_range_bp'][0]:+.0f}..{p['order_range_bp'][1]:+.0f}" \
                if p["order_range_bp"] else ""
            print(f"    {p['bp']:+8.1f} bp  ${p['dollars']:+9,.0f}  {report['labels'][p['name']]}"
                  f"  [CI {p['ci95_bp'][0]:+.0f}..{p['ci95_bp'][1]:+.0f}]{order}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--until", type=date.fromisoformat, default=date(2026, 12, 31))
    r = sub.add_parser("run")
    r.add_argument("--account", default=latest_export())
    r.add_argument("--market", default=latest_market())
    r.add_argument("--json", help="write the report here")
    args = p.parse_args()
    if args.cmd == "fetch":
        fetch(args.until)
        return
    if not args.account or not args.market:
        sys.exit("Need both exports: reconcile_history export, and divergence_study fetch.")
    report = run(args.account, args.market)
    show(report)
    if args.json:
        with open(args.json, "w") as out:
            out.write(compact(report) + "\n")


if __name__ == "__main__":
    main()

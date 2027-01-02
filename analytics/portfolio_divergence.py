"""
How far the live paper account drifted from its backtest, and why.

Both accounts start from the same snapshot of cash and holdings. One then follows the
strategy's rules in engine/portfolio_backtest.py. The other is what Alpaca recorded.
The gap between them is split as follows:

    live - backtest  =  sum of named differences     (Shapley, analytics/attribution.py)
                      + what the simulation misses    (actual holdings - simulated holdings)
                      + marking                       (16:30 snapshot value - official close)

The last two are the unexplained remainder, and are reported rather than folded into
the rest. Pure: takes already-loaded records and price tables, returns plain data.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from analytics.attribution import block_bootstrap_sums, interval, shapley
from analytics.reconciliation import cash_events, clean_positions, norm_side, norm_symbol, parse_ts
from engine.portfolio_backtest import Market, Scenario, generate_signals, run_portfolio
from live.snapshot_health import clean_series
from trading.decision import BUY

NEW_YORK = ZoneInfo("America/New_York")

#: What live's signals were computed on changed twice. Each date was found in git and
#: confirmed against the decision log: signal_agreement() must be perfect.
#: Commit 473c554 asked for split- and dividend-adjusted bars, after the 2026-05-05 run.
ADJUSTED_FROM = date(2026, 5, 6)
#: Until commit b0b42e4, deployed after the 2026-08-28 run, no feed was named and Alpaca
#: served consolidated (SIP) prices. IEX has been named since.
IEX_FROM = date(2026, 8, 31)
#: Commit 4c2d59c: buys limited by cash, not by margin buying power.
CASH_LIMITS_FROM = date(2026, 8, 10)
#: META's sell row was deleted between the runs of 2026-04-30 and 2026-05-01.
META_BLOCKED_FROM = date(2026, 5, 1)
EMPTY_READ = date(2026, 7, 7)
DOUBLE_SUBMIT = date(2026, 3, 17)

LABELS = {
    "july_7_rebuy": "Empty position read on July 7: four holdings bought twice",
    "meta_blocked": "Deleted trade row: META entries blocked",
    "double_submit": "NVDA order submitted twice on March 17",
    "margin_sizing": "Buys sized off margin, not cash, before August 10",
    "test_orders": "Orders placed by the test suite",
    "fill_prices": "Fill prices versus the official open",
    "costs": "Backtest charges 10 bp per trade; paper trading charges only fees",
    "dividends": "Dividends the paper account did not pay",
    "price_feed": "Decisions made on Alpaca prices (unadjusted until May), not Yahoo",
    "not_simulated": "Actual holdings not reproduced by the simulation",
    "marking": "Live valued at 4:30 PM, backtest at the official close",
}

#: What sort of cause each one is. The last two are what the explanation does not cover.
KINDS = {
    "july_7_rebuy": "defect", "meta_blocked": "defect", "double_submit": "defect",
    "margin_sizing": "defect", "test_orders": "defect", "fill_prices": "market",
    "costs": "assumption", "dividends": "simulator", "price_feed": "data",
    "not_simulated": "unexplained", "marking": "unexplained",
}


def _ny_date(value):
    return parse_ts(value).astimezone(NEW_YORK).date()


def live_orders(orders, tracked_ids):
    """Filled orders with the New York dates they were decided and filled on."""
    return [{"decided": _ny_date(o["created_at"]), "filled": _ny_date(o["filled_at"]),
             "filled_at": parse_ts(o["filled_at"]), "ticker": norm_symbol(o["symbol"]),
             "side": norm_side(o["side"]).upper(), "qty": float(o["filled_qty"]),
             "price": float(o["filled_avg_price"]), "tracked": str(o["id"]) in tracked_ids}
            for o in orders if o.get("filled_at") and float(o.get("filled_qty") or 0) > 0]


def live_days(snapshots, sessions):
    """
    The last healthy snapshot of each session: value, cash, {ticker: qty}.

    Defective rows (snapshot_health) and runs on market holidays are left out, so a
    date can be missing. Callers compare on the dates that remain.
    """
    kept, excluded = clean_series(sorted(snapshots, key=lambda s: s["timestamp"]))
    days = {}
    for s in kept:
        days[pd.Timestamp(_ny_date(s["timestamp"]))] = s
    days = {d: {"value": float(s["portfolio_value"]), "cash": float(s["cash"]),
                "positions": clean_positions(s["positions"])}
            for d, s in days.items() if d in sessions}
    return dict(sorted(days.items())), excluded


def build_markets(prices, dividends, strategy, universe):
    """
    (backtest_market, live_market): the same opens, closes and dividends, but
    decisions made on Yahoo prices and on the prices live was served.

    prices: {(source, "raw"|"adjusted"): {"open": frame, "close": frame}}.
    """
    yahoo = prices["yahoo", "raw"]
    sessions = yahoo["open"].index

    def pick(source, kind, field):
        return prices[source, kind][field].reindex(sessions)[universe]

    def splice(before, after, when):
        return pd.concat([before[before.index.date < when], after[after.index.date >= when]])

    def signals(source, kind):
        return generate_signals(strategy, pick(source, kind, "close"))

    base = Market(opens=pick("yahoo", "raw", "open"), closes=pick("yahoo", "raw", "close"),
                  dividends=dividends.reindex(index=sessions, columns=universe, fill_value=0.0).fillna(0.0),
                  signals=signals("yahoo", "adjusted"),
                  reference=pick("yahoo", "raw", "close"))
    # A signal uses 120 days of history from one feed, so splice signals, not prices.
    live = replace(
        base,
        signals=splice(splice(signals("sip", "raw"), signals("sip", "adjusted"), ADJUSTED_FROM),
                       signals("iex", "adjusted"), IEX_FROM),
        reference=splice(pick("sip", "raw", "close"), pick("iex", "raw", "close"), IEX_FROM))
    return base, live


def signal_agreement(logs, signals):
    """(matching, compared, mismatches) of logged live signals against recomputed ones."""
    same, compared, wrong = 0, 0, []
    for log in logs:
        day, ticker = pd.Timestamp(_ny_date(log["timestamp"])), norm_symbol(log["ticker"])
        if day not in signals.index or str(log["signal"]) not in ("0", "1"):
            continue
        compared += 1
        if int(log["signal"]) == int(signals.at[day, ticker]):
            same += 1
        else:
            wrong.append({"date": str(day.date()), "ticker": ticker, "logged": int(log["signal"])})
    return same, compared, wrong


def scenario_builder(orders, activities, start):
    """
    (factors, build) where build(set_of_factors_on) -> (Scenario, use_live_prices).

    Factors that could not have acted after `start` are left out.
    """
    fills = defaultdict(list)
    for o in orders:
        fills[o["filled"], o["ticker"], o["side"]].append((o["qty"], o["price"]))
    fills = {k: sum(q * p for q, p in v) / sum(q for q, _ in v) for k, v in fills.items()}

    def placed(rows):
        return tuple((o["decided"], o["ticker"], o["side"], o["qty"]) for o in rows
                     if o["decided"] >= start)

    nvda = [o for o in orders if o["decided"] == DOUBLE_SUBMIT and not o["tracked"]]
    rebuys = [o for o in orders if o["decided"] == EMPTY_READ and o["side"] == BUY]
    tests = [o for o in orders if not o["tracked"] and o["qty"] == 1]
    posted = {"costs": defaultdict(float), "dividends": defaultdict(float)}
    for e in cash_events(activities):
        kind = {"FEE": "costs", "DIV": "dividends"}.get(e["type"])
        if kind and e["time"].astimezone(NEW_YORK).date() > start:
            posted[kind][e["time"].astimezone(NEW_YORK).date()] += e["cash"]
    meta = frozenset((d.date(), "META") for d in pd.date_range(META_BLOCKED_FROM, "2030-01-01"))

    factors = [f for f, applies in (
        ("july_7_rebuy", placed(rebuys)), ("meta_blocked", True),
        ("double_submit", placed(nvda)), ("margin_sizing", start < CASH_LIMITS_FROM),
        ("test_orders", placed(tests)), ("fill_prices", True), ("costs", True),
        ("dividends", True), ("price_feed", True)) if applies]

    def build(on):
        extra = (placed(rebuys) if "july_7_rebuy" in on else ()) \
            + (placed(nvda) if "double_submit" in on else ()) \
            + (placed(tests) if "test_orders" in on else ())
        postings = defaultdict(float)
        for kind in ("costs", "dividends"):
            if kind in on:
                for d, amount in posted[kind].items():
                    postings[d] += amount
        sc = Scenario(
            pay_dividends="dividends" not in on,
            cash_limits_from=CASH_LIMITS_FROM if "margin_sizing" in on else None,
            blocked_entries=meta if "meta_blocked" in on else frozenset(),
            extra_orders=extra, fills=fills if "fill_prices" in on else {},
            cash_postings=postings)
        return (replace(sc, commission=0.0) if "costs" in on else sc), "price_feed" in on
    return factors, build


def compare_orders(simulated, actual, start, injected=()):
    """
    Shares per (decision date, ticker, side): what matches and what does not.

    injected: the scenario's extra_orders. They are copied from the live record, so a
    match that includes one is not evidence for the simulation; from_rules leaves
    those out.
    """
    def book(rows):
        out = defaultdict(float)
        for o in rows:
            if o["decided"] >= start:
                out[o["decided"], o["ticker"], o["side"]] += o["qty"]
        return out
    sim, act = book(simulated), book(actual)
    differ = [{"date": str(k[0]), "ticker": k[1], "side": k[2],
               "simulated": sim.get(k, 0.0), "live": act.get(k, 0.0)}
              for k in sorted(sim.keys() | act.keys()) if sim.get(k) != act.get(k)]
    matched = {k for k, v in act.items() if sim.get(k) == v}
    copied = {(d, t, side) for d, t, side, _ in injected}
    return {"live": len(act), "matched": len(matched), "from_rules": len(matched - copied),
            "differences": differ}


def fill_quality(orders, opens, start, seed=0):
    """Signed cost of each fill against the official open, in bp. Positive is worse."""
    rows = []
    for o in orders:
        if o["decided"] < start:
            continue
        ref = float(opens.at[pd.Timestamp(o["filled"]), o["ticker"]])
        sign = 1 if o["side"] == BUY else -1
        local = o["filled_at"].astimezone(NEW_YORK)
        rows.append((sign * (o["price"] / ref - 1) * 1e4,
                     (local.hour - 9) * 60 + local.minute - 30 + local.second / 60))
    cost, delay = np.array(rows).T
    draws = np.random.default_rng(seed).choice(cost, size=(10_000, len(cost))).mean(axis=1)
    return {"fills": len(cost), "mean_bp": float(cost.mean()), "median_bp": float(np.median(cost)),
            "mean_ci95_bp": [float(x) for x in np.percentile(draws, [2.5, 97.5])],
            "worst_bp": float(cost.max()), "best_bp": float(cost.min()),
            "median_minutes_after_open": float(np.median(delay)),
            "costs_bp": [round(float(x), 1) for x in sorted(cost)]}


def largest_days(parts, gap, n=5):
    """The sessions on which the gap moved most, each with the cause that moved it most."""
    moves = pd.DataFrame({**parts, "_gap": gap}).diff().dropna()
    out = []
    for day in moves["_gap"].abs().nlargest(n).index:
        total, by_cause = moves.at[day, "_gap"], moves.loc[day].drop("_gap")
        cause = (by_cause * np.sign(total)).idxmax()
        out.append({"date": str(day.date()), "bp": float(total), "main_cause": cause,
                    "main_cause_bp": float(by_cause[cause])})
    return out


def _stats(path):
    r = path.pct_change().dropna()
    return {"return_pct": float(path.iloc[-1] / path.iloc[0] - 1) * 100,
            "max_drawdown_pct": float((path / path.cummax() - 1).min()) * 100,
            "volatility_pct": float(r.std() * np.sqrt(252)) * 100}


def study(name, start, base_market, live_market, days, orders, activities, blocks=(5, 10, 20)):
    """One evaluation window, as a JSON-ready dict plus the daily paths behind it."""
    start_ts = pd.Timestamp(start)
    day0 = days[start_ts]
    factors, build = scenario_builder(orders, activities, start)

    def run(on):
        scenario, live_prices = build(on)
        return run_portfolio(live_market if live_prices else base_market, start,
                             day0["cash"], day0["positions"], scenario)

    result = shapley(factors, lambda on: run(on).equity.to_numpy())
    backtest, as_live = run(frozenset()), run(frozenset(factors))
    sessions = backtest.equity.index

    # Compare on sessions with a healthy snapshot, as changes since the start.
    dates = pd.DatetimeIndex([d for d in days if d >= start_ts and d in sessions])
    at = sessions.get_indexer(dates)
    live = pd.Series([days[d]["value"] for d in dates], index=dates)
    closes = base_market.closes
    held = pd.Series([days[d]["cash"] + sum(q * closes.at[d, t] for t, q in days[d]["positions"].items())
                      for d in dates], index=dates)

    def since(path):
        path = np.asarray(path, float)
        return path - path[0]

    capital = float(live.iloc[0])
    parts = {f: result.parts[f][at] for f in factors}
    parts["not_simulated"] = since(held) - since(as_live.equity.to_numpy()[at])
    parts["marking"] = since(live) - since(held)
    gap = since(live) - since(backtest.equity.to_numpy()[at])
    assert np.allclose(sum(parts.values()), gap), "the parts must add up to the gap"

    names = list(parts)
    daily = np.diff(np.column_stack([*parts.values(), gap]), axis=0) / capital * 1e4
    sums = {b: interval(block_bootstrap_sums(daily, b)) for b in blocks}
    mid = sums[blocks[len(blocks) // 2]]
    bt, lv = backtest.equity.iloc[at], live
    diff = lv.pct_change().dropna() - bt.pct_change().dropna()

    def bp(dollars):
        return float(dollars) / capital * 1e4

    path = pd.DataFrame({"live": lv, "backtest": bt, "gap_bp": gap / capital * 1e4,
                         **{n: p / capital * 1e4 for n, p in parts.items()}}, index=dates)
    path["tracking_error_30"] = diff.rolling(30).std() * np.sqrt(252) * 100
    return {
        "window": name, "start": str(dates[0].date()), "end": str(dates[-1].date()),
        "sessions": len(sessions), "sessions_compared": len(dates),
        "missing_dates": [str(d.date()) for d in sessions.difference(dates)],
        "starting_capital": capital,
        "live": _stats(lv), "backtest": _stats(bt),
        "gap": {"dollars": float(gap[-1]), "bp": bp(gap[-1]), "ci95_bp": list(mid[-1]),
                "ci95_bp_by_block": {str(b): list(s[-1]) for b, s in sums.items()}},
        "tracking_error_pct": float(diff.std() * np.sqrt(252)) * 100,
        "daily_return_correlation": float(np.corrcoef(lv.pct_change().dropna(), bt.pct_change().dropna())[0, 1]),
        "largest_days": largest_days({n: path[n] for n in names}, path["gap_bp"]),
        "parts": [{"name": n, "kind": KINDS[n], "dollars": float(parts[n][-1]), "bp": bp(parts[n][-1]),
                   "ci95_bp": list(mid[i]),
                   "order_range_bp": [bp(x) for x in result.spread[n]] if n in result.spread else None}
                  for i, n in enumerate(names)],
        "backtest_orders": len(backtest.orders), "backtest_commissions": backtest.commissions,
        "backtest_dividends": backtest.dividends,
        "order_match": compare_orders(as_live.orders, orders, start,
                                      build(frozenset(factors))[0].extra_orders),
        "fills": fill_quality(orders, base_market.opens, start),
    }, path

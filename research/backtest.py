"""
Backtest a rule on one stock, or a pair trade on two, over a long history.

    python -m research.backtest AAPL --start 2000-01-01
    python -m research.backtest KO PEP --start 2015-01-01 --monte-carlo

Uses Yahoo's adjusted prices and the live sizing rules, with $100,000 to itself. That makes
it a study of the rule, and not comparable to the live account: for that, see
scripts/divergence_study.py.
"""

import argparse
import sys

import numpy as np

from data.loader import load_data
from engine.backtest_engine import BacktestEngine
from research.monte_carlo import run_monte_carlo
from research.pair_backtest import run_pair
from research.stat_arb import StatArbStrategy
from strategies.momentum import MomentumStrategy


def summary(result):
    values = result["portfolio_values"]
    daily = values.pct_change().dropna()
    return {
        "return": result["total_return"],
        # Zero risk-free rate, 252 trading days.
        "sharpe": daily.mean() / daily.std() * np.sqrt(252) if daily.std() else 0.0,
        "max_drawdown": (values / values.cummax() - 1).min(),
        "trades": result["trades"],
    }


def show(name, s):
    print(f"{name:<24} return {s['return']:+8.2%}   Sharpe {s['sharpe']:5.2f}   "
          f"max drawdown {s['max_drawdown']:7.2%}   trades {s['trades']}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("tickers", nargs="+", help="one for Momentum, two for a pair")
    p.add_argument("--start", default="2015-01-01")
    p.add_argument("--end", default="2025-12-31")
    p.add_argument("--monte-carlo", action="store_true", help="also resample the daily returns")
    args = p.parse_args()
    if len(args.tickers) > 2:
        p.error("one ticker, or two for a pair")

    data = [load_data(t, args.start, args.end) for t in args.tickers]
    if any(d is None or d.empty for d in data):
        sys.exit("No prices returned. Check the symbol and the dates.")
    print(f"{data[0].index[0].date()} to {data[0].index[-1].date()}, {len(data[0]):,} sessions")
    if len(data) == 2:
        result = run_pair(*data, StatArbStrategy(*args.tickers))
        show(f"Pair {args.tickers[0]}-{args.tickers[1]}", summary(result))
    else:
        result = BacktestEngine().run(data[0], MomentumStrategy())
        show(f"Momentum {args.tickers[0]}", summary(result))
        show("Buy and hold", summary(BacktestEngine().run_buyhold(data[0])))

    if args.monte_carlo:
        mc = run_monte_carlo(result["portfolio_values"])
        if "error" in mc:
            sys.exit(mc["error"])
        low, mid, high = (mc["percentiles"][q] for q in (5, 50, 95))
        print(f"Resampled ending value: 5% ${low:,.0f}   median ${mid:,.0f}   95% ${high:,.0f}   "
              f"chance of a gain {mc['probability_profit']:.0%}")


if __name__ == "__main__":
    main()

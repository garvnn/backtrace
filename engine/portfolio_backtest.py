"""
Backtest the whole account: ten tickers, one pot of cash.

engine/backtest_engine.py gives one ticker its own $100,000. The live account trades
ten from shared cash, so no single-ticker curve can be compared with it. This engine
runs the account the way the scheduler does:

  close of day T    decide every ticker, in universe order, on data through T;
                    size each buy off cash at that moment and one shared budget
  open of T+1       every order fills
  close of T+1      mark, and decide again

Whether to trade comes from trading/decision.py and how much from trading/sizing.py,
the modules the live executor uses.

Prices are unadjusted and dividends are paid in cash on the ex-date. Adjusted prices
would change the share counts, which are whole numbers here as they are live.

A Scenario describes one world to simulate. The default is the plain backtest. Its
other settings switch on, one at a time, things that happened to the live account;
analytics/attribution.py uses them to split the gap between the two.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Mapping

import numpy as np
import pandas as pd

from trading.decision import BUY, SELL, decide
from trading.sizing import SessionBudget, SizingPolicy, default_policy
from trading_constants import DEFAULT_COMMISSION


@dataclass(frozen=True)
class Market:
    """Aligned on one session calendar; columns are tickers in universe order."""

    opens: pd.DataFrame      # unadjusted
    closes: pd.DataFrame     # unadjusted
    dividends: pd.DataFrame  # dollars per share on the ex-date, else 0
    signals: pd.DataFrame    # 1 = long, 0 = flat, known at that day's close
    reference: pd.DataFrame  # the close the decision is sized on

    def __post_init__(self):
        for name in ("closes", "dividends", "signals", "reference"):
            other = getattr(self, name)
            if not (other.index.equals(self.opens.index) and other.columns.equals(self.opens.columns)):
                raise ValueError(f"{name} is not aligned with opens")


@dataclass(frozen=True)
class Scenario:
    commission: float = DEFAULT_COMMISSION
    pay_dividends: bool = True
    sizing: SizingPolicy = field(default_factory=default_policy)
    #: Before this date buys were sized off margin buying power, so cash did not limit them.
    cash_limits_from: date | None = None
    #: (decision date, ticker) pairs on which an entry was suppressed.
    blocked_entries: frozenset = frozenset()
    #: (decision date, ticker, side, qty) orders placed outside the strategy's rules.
    extra_orders: tuple = ()
    #: (fill date, ticker, side) -> price, where a fill is known. Otherwise the open.
    fills: Mapping = field(default_factory=dict)
    #: date -> cash posted to the account before that day's close.
    cash_postings: Mapping = field(default_factory=dict)


@dataclass
class PortfolioRun:
    equity: pd.Series
    cash: pd.Series
    positions: pd.DataFrame
    orders: list
    commissions: float
    dividends: float


def generate_signals(strategy, adjusted_closes):
    """One signal column per ticker, from the strategy the live executor runs."""
    return pd.DataFrame({
        t: strategy.generate_signals(pd.DataFrame({"Close": adjusted_closes[t]}))
        for t in adjusted_closes.columns
    }).astype(int)


def run_portfolio(market, start, cash, positions, scenario=None):
    """
    Simulate from the close of `start` to the last session.

    cash and positions are the account's state at that close, before that evening's
    decisions. The first equity value is that state marked at the close, so two runs
    from one state begin equal.
    """
    sc = scenario or Scenario()
    sessions = market.opens.index
    first = sessions.get_loc(pd.Timestamp(start))
    tickers = list(market.opens.columns)
    column = {t: j for j, t in enumerate(tickers)}
    unknown = set(positions) - set(tickers)
    if unknown:
        raise ValueError(f"starting positions outside the universe: {sorted(unknown)}")

    opens, closes = market.opens.to_numpy(float), market.closes.to_numpy(float)
    divs, signals = market.dividends.to_numpy(float), market.signals.to_numpy(int)
    refs = market.reference.to_numpy(float)
    window = slice(first, None)
    if np.isnan(opens[window]).any() or np.isnan(closes[window]).any() or np.isnan(refs[window]).any():
        raise ValueError("missing price inside the simulated window")

    extra = {}
    for day, ticker, side, qty in sc.extra_orders:
        extra.setdefault(day, []).append((ticker, side, float(qty)))

    cash = float(cash)
    held = np.array([float(positions.get(t, 0)) for t in tickers])
    pending, orders = [], []
    commissions = dividends = 0.0
    out_equity, out_cash, out_held = [], [], []

    for i in range(first, len(sessions)):
        day = sessions[i].date()
        if i > first:
            if sc.pay_dividends:
                # Owed on shares held before the open, so a sale on the ex-date still earns it.
                paid = float(held @ divs[i])
                cash += paid
                dividends += paid
            for ticker, side, qty, decided in pending:
                j = column[ticker]
                price = float(sc.fills.get((day, ticker, side), opens[i, j]))
                sign = 1.0 if side == BUY else -1.0
                fee = qty * price * sc.commission
                cash -= sign * qty * price + fee
                commissions += fee
                held[j] += sign * qty
                orders.append({"decided": decided, "filled": day, "ticker": ticker,
                               "side": side, "qty": qty, "price": price})
            cash += float(sc.cash_postings.get(day, 0.0))

        out_equity.append(cash + float(held @ closes[i]))
        out_cash.append(cash)
        out_held.append(held.copy())

        pending = []
        limited = sc.cash_limits_from is None or day >= sc.cash_limits_from
        budget = SessionBudget(cash * sc.sizing.capital_fraction) if limited else None
        for j, ticker in enumerate(tickers):
            hold = "blocked" if (day, ticker) in sc.blocked_entries else None
            action, _ = decide(int(signals[i, j]), held[j], entry_hold=hold)
            if action == BUY:
                capital = cash if limited else float("1e12")
                qty = sc.sizing.shares(capital, refs[i, j], budget.remaining if budget else None)
                if qty > 0:
                    if budget:
                        budget.reserve(qty * refs[i, j])
                    pending.append((ticker, BUY, float(qty), day))
            elif action == SELL:
                pending.append((ticker, SELL, float(held[j]), day))
        pending += [(t, side, qty, day) for t, side, qty in extra.get(day, [])]

    index = sessions[window]
    return PortfolioRun(
        equity=pd.Series(out_equity, index=index), cash=pd.Series(out_cash, index=index),
        positions=pd.DataFrame(out_held, index=index, columns=tickers),
        orders=orders, commissions=commissions, dividends=dividends)

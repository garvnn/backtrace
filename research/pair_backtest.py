"""
Backtest of a two-leg pair trade. Signal at the close of bar T, both legs fill at the open of
T+1, the second leg sized by a rolling hedge ratio.

Research only: no live account has traded this. The live pair executor and its table were
removed in January 2027 without ever having placed an order.
"""

import numpy as np
import pandas as pd

from trading_constants import CAPITAL_FRACTION, DEFAULT_COMMISSION, INITIAL_CAPITAL

#: Each leg's share of the capital that may be deployed.
LEG_FRACTION = 0.45


def run_pair(data_a, data_b, strategy, initial_capital=INITIAL_CAPITAL, commission=DEFAULT_COMMISSION):
    common = data_a.index.intersection(data_b.index)
    data_a = data_a.loc[common].sort_index()
    data_b = data_b.loc[common].sort_index()
    if len(data_a) < strategy.lookback or len(data_b) < strategy.lookback:
        pv = pd.Series([initial_capital] * len(data_a), index=data_a.index)
        return {"portfolio_values": pv, "total_return": 0.0, "trades": 0, "trade_returns": []}

    signal_a, signal_b = strategy.generate_signals_pair(data_a, data_b)
    oa = data_a["Open"].astype(float)
    ob = data_b["Open"].astype(float)
    ca = data_a["Close"].astype(float)
    cb = data_b["Close"].astype(float)

    cash = initial_capital
    shares_a = 0
    shares_b = 0
    state = "flat"
    portfolio_values = []
    trades = 0
    entry_pv = None
    trade_returns = []
    lookback = strategy.lookback

    def beta_at(i):
        if i < lookback:
            return 1.0
        wa = data_a["Close"].iloc[i - lookback : i].values.astype(float)
        wb = data_b["Close"].iloc[i - lookback : i].values.astype(float)
        if len(wa) < 2:
            return 1.0
        return float(np.polyfit(wb, wa, 1)[0])

    def pair_capital(i):
        if i == 0:
            refa, refb = float(ca.iloc[0]), float(cb.iloc[0])
        else:
            refa, refb = float(ca.iloc[i - 1]), float(cb.iloc[i - 1])
        equity = cash + shares_a * refa + shares_b * refb
        return max(0.0, equity) * CAPITAL_FRACTION * LEG_FRACTION, refa, refb

    def open_long_spread(i):
        nonlocal cash, shares_a, shares_b, trades, state, entry_pv
        b = beta_at(i)
        capital, refa, refb = pair_capital(i)
        if refa <= 0 or refb <= 0:
            return
        qty_a = int(capital / refa)
        qty_b = int((capital / refb) * b)
        if qty_a <= 0 or qty_b <= 0:
            return
        poa, pob = float(oa.iloc[i]), float(ob.iloc[i])
        na, nb = qty_a * poa, qty_b * pob
        cash = cash - na + nb
        cash -= (na + nb) * commission
        shares_a, shares_b = qty_a, -qty_b
        state = "long_spread"
        trades += 1
        entry_pv = cash + shares_a * float(ca.iloc[i]) + shares_b * float(cb.iloc[i])

    def open_short_spread(i):
        nonlocal cash, shares_a, shares_b, trades, state, entry_pv
        b = beta_at(i)
        capital, refa, refb = pair_capital(i)
        if refa <= 0 or refb <= 0:
            return
        qty_a = int(capital / refa)
        qty_b = int((capital / refb) * b)
        if qty_a <= 0 or qty_b <= 0:
            return
        poa, pob = float(oa.iloc[i]), float(ob.iloc[i])
        na, nb = qty_a * poa, qty_b * pob
        cash = cash + na - nb
        cash -= (na + nb) * commission
        shares_a, shares_b = -qty_a, qty_b
        state = "short_spread"
        trades += 1
        entry_pv = cash + shares_a * float(ca.iloc[i]) + shares_b * float(cb.iloc[i])

    def close_pair(i):
        nonlocal cash, shares_a, shares_b, trades, state, entry_pv
        poa, pob = float(oa.iloc[i]), float(ob.iloc[i])
        cash = cash + shares_a * poa + shares_b * pob
        cash -= (abs(shares_a * poa) + abs(shares_b * pob)) * commission
        if entry_pv is not None and entry_pv > 0:
            flat_pv = cash
            trade_returns.append((flat_pv - entry_pv) / entry_pv)
        shares_a, shares_b = 0, 0
        state = "flat"
        trades += 1
        entry_pv = None

    for i in range(len(data_a)):
        if i == 0:
            portfolio_values.append(cash + shares_a * float(ca.iloc[i]) + shares_b * float(cb.iloc[i]))
            continue

        sa = int(signal_a.iloc[i - 1])
        sb = int(signal_b.iloc[i - 1])

        if state == "flat":
            if sa == 1 and sb == -1:
                open_long_spread(i)
            elif sa == -1 and sb == 1:
                open_short_spread(i)
        elif state == "long_spread":
            if sa == 0 and sb == 0:
                close_pair(i)
            elif sa == -1 and sb == 1:
                close_pair(i)
                open_short_spread(i)
        elif state == "short_spread":
            if sa == 0 and sb == 0:
                close_pair(i)
            elif sa == 1 and sb == -1:
                close_pair(i)
                open_long_spread(i)

        pv = cash + shares_a * float(ca.iloc[i]) + shares_b * float(cb.iloc[i])
        portfolio_values.append(pv)

    portfolio_values = pd.Series(portfolio_values, index=data_a.index)
    total_return = (float(portfolio_values.iloc[-1]) / initial_capital) - 1.0
    return {
        "portfolio_values": portfolio_values,
        "total_return": total_return,
        "trades": trades,
        "trade_returns": trade_returns,
    }

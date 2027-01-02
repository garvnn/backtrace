"""
Single-ticker backtest: one strategy, one stock, its own cash.

Signal at end of bar T uses data through Close[T]; fills at Open[T+1]. Sizing is the live
policy. It answers "how does this rule behave on this stock over a long history", and it is
not comparable to the live account, which trades ten stocks from one pot of cash. That
comparison is engine/portfolio_backtest.py.
"""

import pandas as pd

from trading.sizing import SizingPolicy
from trading_constants import (
    CAPITAL_FRACTION,
    DEFAULT_COMMISSION,
    INITIAL_CAPITAL,
    MAX_DOLLAR_PER_STOCK,
)


class BacktestEngine:
    def __init__(
        self,
        initial_capital=None,
        commission=None,
        max_dollar_per_stock=None,
        capital_fraction=None,
    ):
        self.initial_capital = float(initial_capital if initial_capital is not None else INITIAL_CAPITAL)
        self.commission = float(commission if commission is not None else DEFAULT_COMMISSION)
        self.max_dollar_per_stock = float(
            max_dollar_per_stock if max_dollar_per_stock is not None else MAX_DOLLAR_PER_STOCK
        )
        self.capital_fraction = float(
            capital_fraction if capital_fraction is not None else CAPITAL_FRACTION
        )
        # The same object the live executor sizes with. Sharing the policy is
        # what makes a backtest/live share count comparable; see trading/sizing.py.
        self.sizing = SizingPolicy(
            max_notional_per_symbol=self.max_dollar_per_stock,
            capital_fraction=self.capital_fraction,
        )

    def run_buyhold(self, data):
        """Buy once on first T+1 open (after day 0), hold; equity marked daily at Close."""
        opens = data["Open"].astype(float)
        closes = data["Close"].astype(float)
        cash = self.initial_capital
        shares = 0
        portfolio_values = []
        trades = 0

        for i in range(len(data)):
            if i == 0:
                portfolio_values.append(cash + shares * float(closes.iloc[i]))
                continue
            exec_open = float(opens.iloc[i])
            ref_close = float(closes.iloc[i - 1])
            if shares == 0 and exec_open > 0 and ref_close > 0:
                qty = self.sizing.shares(cash, ref_close)
                if qty > 0:
                    gross = qty * exec_open
                    cash -= gross * (1.0 + self.commission)
                    shares = qty
                    trades = 1
            pv = cash + shares * float(closes.iloc[i])
            portfolio_values.append(pv)

        portfolio_values = pd.Series(portfolio_values, index=data.index)
        total_return = (float(portfolio_values.iloc[-1]) / self.initial_capital) - 1.0

        return {
            "portfolio_values": portfolio_values,
            "total_return": total_return,
            "trades": trades,
            "trade_returns": [],
        }

    def run(self, data, strategy):
        signals = strategy.generate_signals(data)
        opens = data["Open"].astype(float)
        closes = data["Close"].astype(float)
        cash = self.initial_capital
        shares = 0
        portfolio_values = []
        trades = 0
        entry_invested = None
        trade_returns = []

        for i in range(len(data)):
            if i == 0:
                portfolio_values.append(cash + shares * float(closes.iloc[i]))
                continue

            exec_open = float(opens.iloc[i])
            ref_close = float(closes.iloc[i - 1])
            sig_prev = int(signals.iloc[i - 1])

            if sig_prev == 1 and shares == 0 and exec_open > 0 and ref_close > 0:
                entry_invested = cash
                qty = self.sizing.shares(cash, ref_close)
                if qty > 0:
                    gross = qty * exec_open
                    cash -= gross * (1.0 + self.commission)
                    shares = qty
                    trades += 1
                else:
                    entry_invested = None
            elif sig_prev == 0 and shares > 0 and exec_open > 0:
                gross = shares * exec_open
                cash += gross * (1.0 - self.commission)
                if entry_invested is not None and entry_invested > 0:
                    trade_returns.append((cash - entry_invested) / entry_invested)
                entry_invested = None
                shares = 0
                trades += 1

            pv = cash + shares * float(closes.iloc[i])
            portfolio_values.append(pv)

        portfolio_values = pd.Series(portfolio_values, index=data.index)
        total_return = (float(portfolio_values.iloc[-1]) / self.initial_capital) - 1.0

        return {
            "portfolio_values": portfolio_values,
            "total_return": total_return,
            "trades": trades,
            "trade_returns": trade_returns,
        }

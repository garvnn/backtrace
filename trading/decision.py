"""
When to trade. One implementation, used by the live executor and the portfolio
backtest, for the same reason trading/sizing.py is shared: if the two sides gate
differently, part of the measured divergence is a gating bug.

The executor used to gate on the side of the last row in the trades table. That
made a bookkeeping table an input to trading, and it failed in both directions:

  - META's 2026-04-30 sell row was deleted, so "last signal" stayed BUY and every
    later entry was skipped as unchanged, though the account was flat.
  - AAPL's and UNH's April buy rows were deleted, so nothing stopped the executor
    buying them a second time when Alpaca returned an empty position list on
    2026-07-07.

State now comes from the broker: what is held, and what is already on order.
Pure function, no clients, no I/O.
"""

from __future__ import annotations

BUY, SELL, NO_TRADE = "BUY", "SELL", "NO_TRADE"


def decide(signal, position, open_buy=False, open_sell=False, entry_hold=None):
    """
    (action, reason) for one ticker.

    signal:     1 = want to be long, 0 = want to be flat.
    position:   signed shares actually held.
    open_buy / open_sell: an unfilled order on that side is already working. A DAY
                order placed at 16:30 ET fills at the next open, so until then the
                position alone does not show that the decision was already acted on.
    entry_hold: a reason string when a person has blocked new entries in this
                ticker. Holds never block an exit.
    """
    if signal == 1:
        if position != 0:
            return NO_TRADE, "already_in_position"
        if open_buy:
            return NO_TRADE, "order_pending"
        if entry_hold:
            return NO_TRADE, "entry_held"
        return BUY, "entry_buy_signal"
    if signal == 0:
        if position == 0:
            return NO_TRADE, "already_flat"
        if position < 0:
            return NO_TRADE, "conditions_not_met"
        if open_sell:
            return NO_TRADE, "order_pending"
        return SELL, "exit_sell_signal"
    return NO_TRADE, "conditions_not_met"

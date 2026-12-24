"""
The one place a strategy name and parameters become a strategy object.

The API, the divergence analysis and the scripts all build strategies from a
name; each used to carry its own copy of this mapping.
"""

from __future__ import annotations

from strategies.momentum import MomentumStrategy
from strategies.naming import STAT_ARB, canonical
from strategies.stat_arb import StatArbStrategy


def build_strategy(
    strategy_name: str,
    *,
    lookback_period: int = 120,
    ticker_a: str | None = None,
    ticker_b: str | None = None,
    lookback: int = 60,
    entry_threshold: float = 2.0,
    exit_threshold: float = 0.5,
):
    """Momentum by default; Stat Arb when the name says so and both legs are given."""
    if canonical(strategy_name) == STAT_ARB and ticker_a and ticker_b:
        return StatArbStrategy(
            ticker_a=ticker_a,
            ticker_b=ticker_b,
            lookback=lookback,
            entry_threshold=entry_threshold,
            exit_threshold=exit_threshold,
        )
    return MomentumStrategy(lookback_period=lookback_period)

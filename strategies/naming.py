"""
The one place that knows what a strategy is called.

Canonical names are the display names: "Momentum" and "Stat Arb".

"MA Crossover" is retired - it was a backtest-only strategy that never traded
live - but production rows still carry it, some under its older storage key
"MeanReversion". Those spellings stay readable here so historical trades and
backtests keep resolving to one name. Nothing writes them any more.
"""

from __future__ import annotations

MOMENTUM = "Momentum"
MA_CROSSOVER = "MA Crossover"  # retired; read-side only
STAT_ARB = "Stat Arb"

#: Legacy spelling -> canonical. Read side only; nothing writes these.
_LEGACY_ALIASES = {
    "meanreversion": MA_CROSSOVER,
    "mean reversion": MA_CROSSOVER,
    "mean_reversion": MA_CROSSOVER,
    "ma crossover": MA_CROSSOVER,
    "macrossover": MA_CROSSOVER,
    "momentum": MOMENTUM,
    "stat arb": STAT_ARB,
    "statarb": STAT_ARB,
    "stat_arb": STAT_ARB,
}

#: Spellings a stored row might use for a canonical strategy, for DB lookups
#: that must match both new and pre-rename rows.
_STORAGE_ALIASES = {
    MA_CROSSOVER: (MA_CROSSOVER, "MeanReversion"),
    MOMENTUM: (MOMENTUM,),
    STAT_ARB: (STAT_ARB,),
}


def canonical(strategy: str) -> str:
    """
    Any known spelling -> the canonical display name.

    Unrecognised names pass through unchanged: this normalises the spellings
    the project has actually used, it does not validate strategy names.
    """
    if not strategy:
        return MOMENTUM
    s = strategy.strip()
    return _LEGACY_ALIASES.get(s.lower(), s)


def storage_aliases(strategy: str) -> tuple[str, ...]:
    """
    Every spelling a stored row might use for this strategy, canonical first.

    Query with all of them, or pre-rename rows become invisible.
    """
    return _STORAGE_ALIASES.get(canonical(strategy), (canonical(strategy),))


def matches(stored: str, requested: str) -> bool:
    """True if a stored strategy string refers to the requested strategy."""
    return canonical(stored) == canonical(requested)

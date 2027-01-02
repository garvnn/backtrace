"""
Split the gap between two simulated accounts among the differences between them.

Given n named differences, each either off (as in the backtest) or on (as it
happened live), the effect of one depends on which others are already on: a duplicate
purchase uses up cash that then limits a later buy. Switching them on in some fixed
order would credit that interaction to whichever came later, so the answer would
depend on an arbitrary choice.

The Shapley value averages over every order. The parts add up to the whole gap
exactly, and the spread across orders says how much the choice would have mattered.
It costs 2**n simulations, which is cheap for the nine differences used here.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from math import factorial

import numpy as np


@dataclass
class Attribution:
    base: np.ndarray       # path with everything off
    full: np.ndarray       # path with everything on
    parts: dict            # name -> path of its contribution; these sum to full - base
    spread: dict           # name -> (smallest, largest) final effect over every order


def shapley(factors, simulate):
    """
    factors: names. simulate(frozenset_of_names_on) -> 1-D path.

    The value is taken at each date separately, so each part is itself a path.
    """
    factors = list(factors)
    n = len(factors)
    value = {}
    for k in range(n + 1):
        for on in combinations(factors, k):
            key = frozenset(on)
            value[key] = np.asarray(simulate(key), dtype=float)
    parts, spread = {}, {}
    for f in factors:
        others = [g for g in factors if g != f]
        total, ends = 0.0, []
        for k in range(n):
            weight = factorial(k) * factorial(n - k - 1) / factorial(n)
            for on in combinations(others, k):
                key = frozenset(on)
                effect = value[key | {f}] - value[key]
                total = total + weight * effect
                ends.append(float(effect[-1]))
        parts[f] = total
        spread[f] = (min(ends), max(ends))
    return Attribution(value[frozenset()], value[frozenset(factors)], parts, spread)


def block_bootstrap_sums(daily, block, samples=10_000, seed=0):
    """
    Resampled totals of a daily series, by circular blocks.

    daily: (days,) or (days, series). Every series is resampled on the same days, so
    components stay paired with each other and with the total. Blocks keep runs of
    related days together; independent draws would understate the uncertainty.
    """
    x = np.asarray(daily, dtype=float)
    if x.ndim == 1:
        x = x[:, None]
    days = len(x)
    if not 1 <= block <= days:
        raise ValueError(f"block must be between 1 and {days}")
    rng = np.random.default_rng(seed)
    count = -(-days // block)
    starts = rng.integers(0, days, size=(samples, count))
    picks = ((starts[:, :, None] + np.arange(block)) % days).reshape(samples, -1)[:, :days]
    return np.stack([x[picks, j].sum(axis=1) for j in range(x.shape[1])], axis=1)


def interval(sums, level=0.95):
    """Percentile interval for each column of block_bootstrap_sums."""
    tail = (1 - level) / 2 * 100
    return [(float(lo), float(hi)) for lo, hi in
            zip(*np.percentile(sums, [tail, 100 - tail], axis=0), strict=True)]

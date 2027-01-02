"""The research area runs, and the live service does not depend on it."""

import subprocess
import sys

import numpy as np
import pandas as pd

from research.monte_carlo import run_monte_carlo
from research.pair_backtest import run_pair
from research.stat_arb import StatArbStrategy


def _prices(closes):
    index = pd.bdate_range("2024-01-01", periods=len(closes))
    return pd.DataFrame({"Open": closes, "Close": closes}, index=index)


def test_a_pair_that_diverges_and_returns_makes_money():
    rng = np.random.default_rng(1)
    base = 100 + rng.normal(0, 0.2, 120).cumsum()
    spread = rng.normal(0, 0.1, 120)
    spread[80:90] += np.linspace(0, 6, 10)
    spread[90:95] += np.linspace(5, 0, 5)
    result = run_pair(_prices(base + spread), _prices(base), StatArbStrategy("A", "B"), commission=0.0)
    assert result["trades"] >= 2
    assert result["total_return"] > 0


def test_a_pair_without_enough_history_does_not_trade():
    flat = _prices(np.full(30, 100.0))
    assert run_pair(flat, flat, StatArbStrategy("A", "B"))["trades"] == 0


def test_monte_carlo_is_reproducible():
    values = pd.Series(100_000 * np.cumprod(1 + np.random.default_rng(0).normal(0.0005, 0.01, 250)))
    first = run_monte_carlo(values, num_simulations=200)
    assert first == run_monte_carlo(values, num_simulations=200)
    assert first["percentiles"][5] < first["percentiles"][50] < first["percentiles"][95]


def test_the_live_service_does_not_import_research():
    code = ("import sys, live.scheduler, live.api; "
            "bad = [m for m in sys.modules if m == 'research' or m.startswith('research.')]; "
            "sys.exit(str(bad) if bad else 0)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr

"""Unit tests for analytics/bootstrap (no network)."""

import numpy as np
import pandas as pd

from analytics.bootstrap import bootstrap_confidence_intervals
from trading_constants import INITIAL_CAPITAL


def test_bootstrap_ci_width():
    dates = pd.date_range("2024-01-01", periods=80, freq="B")
    rng = np.random.default_rng(0)
    r = rng.normal(0.0005, 0.01, len(dates))
    eq = pd.Series(INITIAL_CAPITAL * np.cumprod(1.0 + r), index=dates)
    out = bootstrap_confidence_intervals(eq, n_samples=200, rng=np.random.default_rng(1))
    lo, hi = out["return_ci_95"]
    assert lo is not None and hi is not None
    assert lo <= hi

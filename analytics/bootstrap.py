"""
Bootstrap confidence intervals for a strategy's total return and Sharpe ratio.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from analytics.benchmark import daily_returns_from_equity, sharpe_from_daily_returns
from trading_constants import INITIAL_CAPITAL


def bootstrap_confidence_intervals(
    equity_series: pd.Series,
    *,
    n_samples: int = 1000,
    alpha: float = 0.05,
    rng: np.random.Generator | None = None,
) -> dict[str, Any]:
    """IID resample of daily returns; compound path per draw for total return and Sharpe."""
    rng = rng or np.random.default_rng()
    if equity_series is None or len(equity_series) < 10:
        return {
            "return_ci_95": [None, None],
            "sharpe_ci_95": [None, None],
            "distribution_summary": {"n": 0},
        }
    dr = daily_returns_from_equity(equity_series.astype(float)).dropna()
    if len(dr) < 10:
        return {
            "return_ci_95": [None, None],
            "sharpe_ci_95": [None, None],
            "distribution_summary": {"n": len(dr)},
        }
    n = len(dr)
    rets_out: list[float] = []
    sharpes_out: list[float] = []
    for _ in range(n_samples):
        sample = dr.iloc[rng.integers(0, n, size=n)].values
        path = INITIAL_CAPITAL * np.cumprod(1.0 + sample)
        rets_out.append(float(path[-1] / INITIAL_CAPITAL - 1.0))
        sharpes_out.append(sharpe_from_daily_returns(pd.Series(sample)))
    lo, hi = alpha / 2, 1.0 - alpha / 2
    return {
        "return_ci_95": [float(np.quantile(rets_out, lo)), float(np.quantile(rets_out, hi))],
        "sharpe_ci_95": [float(np.quantile(sharpes_out, lo)), float(np.quantile(sharpes_out, hi))],
        "distribution_summary": {
            "n_bootstrap": n_samples,
            "return_mean": float(np.mean(rets_out)),
            "return_std": float(np.std(rets_out)),
            "sharpe_mean": float(np.mean(sharpes_out)),
            "sharpe_std": float(np.std(sharpes_out)),
        },
    }

"""The portfolio engine, on markets small enough to check by hand."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from engine.portfolio_backtest import Market, Scenario, generate_signals, run_portfolio
from strategies.momentum import MomentumStrategy
from trading.sizing import SizingPolicy

DAYS = pd.bdate_range("2026-03-16", periods=5)
POLICY = SizingPolicy(max_notional_per_symbol=10_000, capital_fraction=0.95)


def frame(**cols):
    return pd.DataFrame({k: np.broadcast_to(v, len(DAYS)).astype(float) for k, v in cols.items()},
                        index=DAYS)


def market(opens, closes, signals, dividends=None, reference=None):
    closes = frame(**closes)
    return Market(opens=frame(**opens), closes=closes, signals=frame(**signals).astype(int),
                  dividends=frame(**(dividends or {t: 0 for t in closes})),
                  reference=closes if reference is None else frame(**reference))


def free(**kw):
    return Scenario(commission=0.0, sizing=POLICY, **kw)


def test_decides_at_the_close_and_fills_at_the_next_open():
    m = market({"A": [1, 110, 1, 1, 130]}, {"A": [100, 120, 120, 125, 125]}, {"A": [1, 1, 1, 0, 0]})
    run = run_portfolio(m, DAYS[0], 50_000, {}, free())
    assert [(o["side"], o["filled"], o["qty"], o["price"]) for o in run.orders] == [
        ("BUY", DAYS[1].date(), 100, 110), ("SELL", DAYS[4].date(), 100, 130)]
    # 100 shares: sized on the 100 close, not the 110 fill.
    assert run.equity.tolist() == [50_000, 51_000, 51_000, 51_500, 52_000]


def test_no_lookahead():
    """Changing anything after day T leaves every value up to T alone."""
    rng = np.random.default_rng(0)
    px = 100 + rng.normal(0, 2, 5).cumsum()
    sig = [1, 0, 1, 0, 1]
    a = run_portfolio(market({"A": px}, {"A": px + 1}, {"A": sig}), DAYS[0], 50_000, {}, free())
    px2, sig2 = px.copy(), sig.copy()
    px2[3:] *= 5
    sig2[3] = 1
    b = run_portfolio(market({"A": px2}, {"A": px2 + 1}, {"A": sig2}), DAYS[0], 50_000, {}, free())
    assert a.equity[:3].tolist() == b.equity[:3].tolist()
    assert a.equity.iloc[-1] != b.equity.iloc[-1]


def test_tickers_share_one_budget_in_universe_order():
    m = market({"A": 100, "B": 100, "C": 100}, {"A": 100, "B": 100, "C": 100}, {"A": 1, "B": 1, "C": 1})
    run = run_portfolio(m, DAYS[0], 16_000, {}, free())
    # 95% of 16,000 is 15,200: a full 10,000 for A, what is left for B, nothing for C.
    assert [(o["ticker"], o["qty"]) for o in run.orders[:2]] == [("A", 100), ("B", 52)]
    assert run.cash.min() >= 0


def test_money_from_a_sale_is_not_spendable_the_same_evening():
    m = market({"A": 100, "B": 100}, {"A": 100, "B": 100}, {"A": 0, "B": 1})
    run = run_portfolio(m, DAYS[0], 1_000, {"A": 50}, free())
    assert [(o["ticker"], o["qty"], o["filled"]) for o in run.orders[:2]] == [
        ("A", 50, DAYS[1].date()), ("B", 9, DAYS[1].date())]


def test_equity_changes_only_by_price_moves_costs_and_dividends():
    rng = np.random.default_rng(1)
    cols = "ABCD"
    opens = {t: 50 + rng.normal(0, 1, 5).cumsum() for t in cols}
    closes = {t: opens[t] + rng.normal(0, 1, 5) for t in cols}
    sig = {t: rng.integers(0, 2, 5) for t in cols}
    div = {t: rng.choice([0, 0.5], 5) for t in cols}
    m = market(opens, closes, sig, div)
    run = run_portfolio(m, DAYS[0], 30_000, {"A": 10}, Scenario(commission=0.001, sizing=POLICY))
    held, pnl = run.positions, 0.0
    for prev, day in zip(DAYS, DAYS[1:], strict=False):
        before, after = held.loc[prev], held.loc[day]
        pnl += (before * (m.opens.loc[day] - m.closes.loc[prev])).sum()
        pnl += (after * (m.closes.loc[day] - m.opens.loc[day])).sum()
    assert run.equity.iloc[-1] - run.equity.iloc[0] == pytest.approx(
        pnl - run.commissions + run.dividends)


def test_dividend_goes_to_whoever_held_before_the_ex_date():
    m = market({"A": 100}, {"A": 100}, {"A": [0, 1, 1, 1, 1]}, {"A": [0, 2, 0, 0, 0]})
    assert run_portfolio(m, DAYS[0], 50_000, {"A": 10}, free()).dividends == 20
    assert run_portfolio(m, DAYS[0], 50_000, {}, free()).dividends == 0


def test_scenario_switches_do_what_they_say():
    m = market({"A": 100}, {"A": 100}, {"A": 1})
    day0, day1 = DAYS[0].date(), DAYS[1].date()
    blocked = frozenset((d.date(), "A") for d in DAYS)
    assert run_portfolio(m, DAYS[0], 50_000, {}, free(blocked_entries=blocked)).orders == []
    filled = run_portfolio(m, DAYS[0], 50_000, {}, free(fills={(day1, "A", "BUY"): 101.0}))
    assert filled.equity.iloc[-1] == 50_000 - 100
    doubled = run_portfolio(m, DAYS[0], 50_000, {}, free(extra_orders=((day0, "A", "BUY", 100),)))
    assert doubled.positions["A"].iloc[-1] == 200
    margin = run_portfolio(m, DAYS[0], 1_000, {}, free(cash_limits_from=date(2030, 1, 1)))
    assert margin.cash.iloc[-1] == 1_000 - 10_000
    posted = run_portfolio(m, DAYS[0], 50_000, {}, free(cash_postings={day1: -4.5}))
    assert posted.equity.iloc[-1] == 49_995.5


def test_refuses_gaps_and_unknown_holdings():
    m = market({"A": [1, np.nan, 1, 1, 1]}, {"A": 1}, {"A": 0})
    with pytest.raises(ValueError, match="missing price"):
        run_portfolio(m, DAYS[0], 1, {})
    with pytest.raises(ValueError, match="outside the universe"):
        run_portfolio(market({"A": 1}, {"A": 1}, {"A": 0}), DAYS[0], 1, {"ZZZ": 1})


def test_signals_come_from_the_live_strategy():
    idx = pd.bdate_range("2025-01-01", periods=130)
    sig = generate_signals(MomentumStrategy(), pd.DataFrame(
        {"UP": np.arange(130) + 100.0, "DOWN": 300.0 - np.arange(130)}, index=idx))
    assert sig["UP"].iloc[-1] == 1 and sig["DOWN"].iloc[-1] == 0
    assert (sig.iloc[:120] == 0).all().all()


def test_one_ticker_matches_the_single_ticker_engine():
    from engine.backtest_engine import BacktestEngine
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2024-01-01", periods=500)
    close = pd.Series(100 * np.exp(rng.normal(0, 0.02, 500).cumsum()), index=idx)
    data = pd.DataFrame({"Open": close.shift(1).fillna(100) * 1.001, "Close": close})
    old = BacktestEngine().run(data, MomentumStrategy())
    one = lambda s: pd.DataFrame({"A": s})  # noqa: E731
    m = Market(opens=one(data["Open"]), closes=one(close), dividends=one(close * 0),
               signals=generate_signals(MomentumStrategy(), one(close)), reference=one(close))
    new = run_portfolio(m, idx[0], 100_000, {})
    assert len(new.orders) == old["trades"] > 10
    np.testing.assert_allclose(new.equity.to_numpy(), old["portfolio_values"].to_numpy())

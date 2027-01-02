"""
Plant known differences in a made-up live account and check the study finds them.
"""

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from analytics import portfolio_divergence as pd_
from engine.portfolio_backtest import Scenario, run_portfolio
from strategies.momentum import MomentumStrategy

UNIVERSE = ["AAPL", "META", "NVDA", "XOM"]
START = date(2026, 9, 17)
SLIP = 0.0005  # every planted fill is 5 bp worse than the open


@pytest.fixture(scope="module")
def planted():
    rng = np.random.default_rng(11)
    idx = pd.bdate_range("2026-01-05", "2026-12-31")
    walk = np.exp(rng.normal(0.0002, 0.02, (len(idx), 4)).cumsum(axis=0))
    close = pd.DataFrame(100 * walk, index=idx, columns=UNIVERSE)
    book = {"open": close * (1 + rng.normal(0, 0.004, close.shape)), "close": close}
    # Live's feed disagrees with Yahoo by a few bp, as the real ones do.
    other = {k: v * (1 + rng.normal(0, 0.0003, v.shape)) for k, v in book.items()}
    prices = {("yahoo", "raw"): book, ("yahoo", "adjusted"): book}
    prices |= {(src, kind): other for src in ("sip", "iex") for kind in ("raw", "adjusted")}
    dividends = pd.DataFrame({"AAPL": [0.27]}, index=[pd.Timestamp("2026-11-12")])
    base, live = pd_.build_markets(prices, dividends, MomentumStrategy(), UNIVERSE)

    fills = {(d.date(), t, side): float(base.opens.at[d, t]) * (1 + sign * SLIP)
             for d in idx for t in UNIVERSE for side, sign in (("BUY", 1), ("SELL", -1))}
    blocked = frozenset((d.date(), "META") for d in idx)
    truth = run_portfolio(live, START, 40_000, {"AAPL": 10}, Scenario(
        commission=0.0, pay_dividends=False, blocked_entries=blocked, fills=fills))

    def stamp(day, hour, minute):
        # 16:30 and 09:32 New York in winter or summer time, as UTC.
        local = datetime.combine(day, time(hour, minute), pd_.NEW_YORK)
        return local.astimezone(pd_.ZoneInfo("UTC")).isoformat()

    orders = [{"id": str(i), "created_at": stamp(o["decided"], 16, 30),
               "filled_at": stamp(o["filled"], 9, 32), "symbol": o["ticker"],
               "side": o["side"].lower(), "filled_qty": o["qty"], "filled_avg_price": o["price"]}
              for i, o in enumerate(truth.orders)]
    snapshots = [{"timestamp": stamp(d.date(), 16, 30), "portfolio_value": truth.equity[d],
                  "cash": truth.cash[d], "positions": {t: q for t, q in truth.positions.loc[d].items() if q}}
                 for d in truth.equity.index]
    days, _ = pd_.live_days(snapshots, idx)
    parsed = pd_.live_orders(orders, {o["id"] for o in orders})
    report, paths = pd_.study("planted", START, base, live, days, parsed, [])
    return SimpleNamespace(report=report, paths=paths, truth=truth, live=live, base=base, parsed=parsed, days=days)


def part(report, name):
    return next(p for p in report["parts"] if p["name"] == name)


def test_every_planted_order_is_reproduced_from_the_rules(planted):
    m = planted.report["order_match"]
    assert m["live"] == len(planted.truth.orders) > 5
    assert m["matched"] == m["from_rules"] == m["live"] and m["differences"] == []


def test_a_session_without_a_reading_is_named(planted):
    assert planted.report["missing_dates"] == []
    gone = sorted(planted.days)[3]
    days = {d: v for d, v in planted.days.items() if d != gone}
    report, _ = pd_.study("gap", START, planted.base, planted.live, days, planted.parsed, [])
    assert report["missing_dates"] == [str(gone.date())]


def test_nothing_is_left_unexplained(planted):
    assert part(planted.report, "not_simulated")["dollars"] == pytest.approx(0, abs=1e-6)
    assert part(planted.report, "marking")["dollars"] == pytest.approx(0, abs=1e-6)


def test_parts_add_up_to_the_gap(planted):
    r = planted.report
    assert sum(p["dollars"] for p in r["parts"]) == pytest.approx(r["gap"]["dollars"])


def test_planted_slippage_is_measured(planted):
    f = planted.report["fills"]
    assert f["mean_bp"] == pytest.approx(5, abs=1e-6)
    assert f["median_minutes_after_open"] == 2
    assert part(planted.report, "fill_prices")["dollars"] < 0


def test_later_window_drops_differences_that_ended_before_it(planted):
    names = {p["name"] for p in planted.report["parts"]}
    assert not names & {"july_7_rebuy", "double_submit", "margin_sizing", "test_orders"}


def test_a_wrong_simulation_shows_up_as_a_remainder(planted):
    """The check above would be worthless if the remainder were always zero."""
    tampered = [dict(o) for o in planted.parsed]
    tampered[0]["qty"] += 7
    m = pd_.compare_orders(planted.truth.orders, tampered, START)
    assert m["matched"] == m["live"] - 1 and len(m["differences"]) == 1


def test_signal_agreement_counts_and_names_a_mismatch(planted):
    day = planted.live.signals.index[-1]
    sig = int(planted.live.signals.at[day, "AAPL"])
    logs = [{"timestamp": f"{day.date()}T21:30:01", "ticker": "AAPL", "signal": str(s)}
            for s in (sig, 1 - sig)]
    holiday = {"timestamp": "2026-09-19T20:30:00", "ticker": "AAPL", "signal": "1"}
    assert pd_.signal_agreement([*logs, holiday], planted.live.signals) == (
        1, 2, [{"date": str(day.date()), "ticker": "AAPL", "logged": 1 - sig}])


def test_evening_orders_belong_to_the_new_york_day():
    """The test suite's orders on 4 August were placed at 22:03 ET, which is 5 August in UTC."""
    o, = pd_.live_orders([{"id": "x", "created_at": "2026-08-05T02:03:01Z", "symbol": "AAPL",
                           "filled_at": "2026-08-05T13:31:44Z", "side": "buy",
                           "filled_qty": "1", "filled_avg_price": "308.45"}], set())
    assert (o["decided"], o["filled"]) == (date(2026, 8, 4), date(2026, 8, 4) + timedelta(days=1))

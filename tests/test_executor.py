"""
Executor full test: all 10 SPY tickers, data fetch, signal generation, mocked trade placement.
Verifies database logging and error handling. Does NOT place real orders.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock


# Top 10 SPY tickers (must match scheduler)
TOP_10_SPY = [
    "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN",
    "META", "TSLA", "BRK.B", "UNH", "XOM",
]


def _mock_trading_client():
    """Create a mock TradingClient: no real orders, fake account and positions."""
    client = MagicMock()
    account = MagicMock()
    account.portfolio_value = 100000.0
    account.cash = 100000.0
    account.buying_power = 95000.0
    client.get_account.return_value = account
    client.get_all_positions.return_value = []

    def _submit(order_data):
        # Alpaca echoes the submitted client_order_id back on the created order
        # (generating one if the caller omitted it), so the mock does too - the
        # executor persists that field and a bare MagicMock is not a value
        # sqlite can bind.
        order = MagicMock()
        order.id = "mock-order-id"
        order.status = "accepted"
        order.client_order_id = getattr(order_data, "client_order_id", None) or "mock-client-order-id"
        order.filled_qty = None
        order.filled_avg_price = None
        return order

    client.submit_order.side_effect = _submit
    return client


def _mock_data_client_empty():
    """Mock data client that returns empty DataFrame (e.g. bad ticker / no data)."""
    client = MagicMock()
    import pandas as pd
    client.get_stock_bars.return_value = MagicMock(df=pd.DataFrame())
    return client


def _mock_data_client_failure():
    """Mock data client that raises (API failure)."""
    client = MagicMock()
    client.get_stock_bars.side_effect = Exception("Rate limit / network error")
    return client


def run_all_tickers_mock_only():
    """
    Run executor tests with fully mocked Alpaca (no API keys needed).
    Tests: strategy runs, signal generation, execute_signal path with mock client.
    """
    import pandas as pd
    from strategies.momentum import MomentumStrategy

    results = []
    for ticker in TOP_10_SPY:
        r = {"ticker": ticker, "data_ok": False, "signal_ok": False, "executed_mock": False, "error": None}
        try:
            with patch.dict(os.environ, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"}, clear=False):
                with patch("live.executor.TradingClient", return_value=_mock_trading_client()):
                    with patch("live.executor.StockHistoricalDataClient") as MockData:
                        mock_bars = MagicMock()
                        n = 100
                        idx = pd.DatetimeIndex(pd.date_range("2024-01-01", periods=n, freq="B"))
                        import numpy as np
                        mock_bars.df = pd.DataFrame({
                            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0 + np.arange(n) * 0.1,
                            "volume": 1e6,
                        }, index=idx)
                        mock_bars.df.index.name = "timestamp"
                        MockData.return_value.get_stock_bars.return_value = mock_bars
                        from live.executor import StrategyExecutor
                        from live.database import Database
                        fd, db_path = tempfile.mkstemp(suffix=".db")
                        os.close(fd)
                        db = Database(db_path)
                        db.get_last_executed_signal = MagicMock(return_value=None)
                        with patch("live.executor.Database", return_value=db):
                            ex = StrategyExecutor(MomentumStrategy(), ticker=ticker)
                        ex.trading_client = _mock_trading_client()
                        ex.db = db
                        data = ex.get_historical_data(days=90)
                        if data is not None and len(data) >= 30:
                            r["data_ok"] = True
                        signals = MomentumStrategy().generate_signals(data)
                        r["signal_ok"] = True
                        ex.execute_signal(signals.iloc[-1], data)
                        r["executed_mock"] = True
                        if os.path.exists(db_path):
                            os.remove(db_path)
        except Exception as e:
            r["error"] = str(e)
        results.append(r)
    return results


def test_every_ticker_runs_end_to_end_with_a_mocked_broker():
    for r in run_all_tickers_mock_only():
        assert r["error"] is None and r["executed_mock"], r


def test_error_handling_bad_ticker(tmp_path):
    """No bars for a ticker: nothing is ordered, and the log says why."""
    from live.database import Database
    from live.executor import StrategyExecutor
    from strategies.momentum import MomentumStrategy
    client = _mock_trading_client()
    with patch.dict(os.environ, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"}, clear=False), \
            patch("live.executor.TradingClient", return_value=client), \
            patch("live.executor.StockHistoricalDataClient", return_value=_mock_data_client_empty()):
        ex = StrategyExecutor(MomentumStrategy(), ticker="INVALIDTICKER999")
        ex.db = Database(str(tmp_path / "t.db"))
        ex.run()
    assert not client.submit_order.called
    assert ex.db.get_execution_logs()[0]["reason"] == "insufficient_data"


def test_session_budget_caps_cumulative_spend_across_tickers():
    """
    Two tickers, each individually within MAX_DOLLAR_PER_STOCK and buying_power,
    but sharing a SessionBudget smaller than their combined per-stock caps.
    Without the shared budget, each would buy up to MAX_DOLLAR_PER_STOCK
    independently (over-spending real cash via margin); with it, the second
    ticker's buy must be sized down to whatever's left.
    """
    import pandas as pd
    from live.executor import StrategyExecutor, SessionBudget
    from strategies.momentum import MomentumStrategy
    from live.database import Database
    from trading_constants import MAX_DOLLAR_PER_STOCK

    data = pd.DataFrame(
        {"Open": [100] * 5, "High": [101] * 5, "Low": [99] * 5, "Close": [100.0] * 5, "Volume": [1e6] * 5},
        index=pd.date_range("2024-01-01", periods=5, freq="D"),
    )

    # Session budget smaller than 2x MAX_DOLLAR_PER_STOCK: the two tickers'
    # per-stock caps ($10k each = $20k) would together exceed it ($15k).
    budget = SessionBudget(15000.0)
    assert budget.remaining == 15000.0

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        # High buying_power (as on a margin account, matching the real account
        # this was diagnosed on) so the OLD per-stock-only cap would let both
        # tickers buy the full MAX_DOLLAR_PER_STOCK ($10k) each = $20k total.
        mock_client = _mock_trading_client()
        with patch.dict(os.environ, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"}, clear=False):
            with patch("live.executor.TradingClient", return_value=mock_client):
                db = Database(db_path)
                db.get_last_executed_signal = MagicMock(return_value=None)
                with patch("live.executor.Database", return_value=db):
                    ex_a = StrategyExecutor(MomentumStrategy(), ticker="AAA", session_budget=budget)
                    ex_b = StrategyExecutor(MomentumStrategy(), ticker="BBB", session_budget=budget)

            ex_a.execute_signal(1, data)
            assert budget.remaining == 5000.0, f"expected $5,000 left after first buy, got {budget.remaining}"

            ex_b.execute_signal(1, data)
            assert budget.remaining == 0.0, f"expected $0 left after second buy, got {budget.remaining}"

        calls = mock_client.submit_order.call_args_list
        assert len(calls) == 2, f"expected 2 orders submitted, got {len(calls)}"
        qty_a = calls[0].args[0].qty
        qty_b = calls[1].args[0].qty
        assert qty_a == 100, f"first buy should be full $10k/$100 = 100 shares, got {qty_a}"
        assert qty_b == 50, f"second buy should be capped to remaining $5k/$100 = 50 shares (not another {int(MAX_DOLLAR_PER_STOCK/100)}), got {qty_b}"
    finally:
        if os.path.exists(db_path):
            os.remove(db_path)


def _account(portfolio_value, cash):
    a = MagicMock()
    a.portfolio_value = portfolio_value
    a.cash = cash
    a.buying_power = float(cash) * 2
    return a


def _position(symbol, qty, market_value):
    p = MagicMock()
    p.symbol = symbol
    p.qty = qty
    p.market_value = market_value
    return p


def _snapshot_executor(db_path, account_reads, position_reads):
    """Executor whose account/position reads are scripted per call."""
    from strategies.momentum import MomentumStrategy
    from live.database import Database
    from live.executor import StrategyExecutor

    client = MagicMock()
    client.get_account.side_effect = list(account_reads)
    client.get_all_positions.side_effect = list(position_reads)

    db = Database(db_path)
    db.get_last_executed_signal = MagicMock(return_value=None)
    with patch.dict(os.environ, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"}, clear=False):
        with patch("live.executor.TradingClient", return_value=client):
            with patch("live.executor.Database", return_value=db):
                ex = StrategyExecutor(MomentumStrategy(), ticker="AAPL")
    ex.trading_client = client
    ex.db = db
    return ex, db


def test_snapshot_refused_when_value_omits_positions():
    """
    The 2026-07-07 production defect: Alpaca reports portfolio_value == cash
    while six positions are held. Persisting that row put a 61% drawdown on a
    curve whose real return is +1.65%, so it must not be written.
    """
    from live import snapshot_health

    held = [_position("AAPL", 10, 62_534.06)]
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        # Both reads bad: the retry does not rescue it.
        ex, db = _snapshot_executor(
            db_path,
            account_reads=[_account(43_135.33, 43_135.33), _account(43_135.33, 43_135.33)],
            position_reads=[held, held],
        )
        with patch.object(snapshot_health, "SNAPSHOT_RETRY_DELAY_SECONDS", 0):
            with patch("live.executor.SNAPSHOT_RETRY_DELAY_SECONDS", 0):
                result = ex.log_portfolio_snapshot()

        assert result is None, "refusal must be signalled to the caller"
        assert db.get_portfolio_history() == [], "no snapshot row may be written"
        logs = db.get_execution_logs()
        assert any(
            (row[5] if not isinstance(row, dict) else row.get("action")) == "NO_SNAPSHOT"
            for row in logs
        ), "the refusal must be recorded in execution_logs"
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_snapshot_retry_rescues_a_mid_mark_reading():
    """The defect is transient, so one re-read should recover the real state."""
    from live import snapshot_health

    held = [_position("AAPL", 10, 62_534.06)]
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _snapshot_executor(
            db_path,
            account_reads=[_account(43_135.33, 43_135.33), _account(105_669.41, 43_135.35)],
            position_reads=[[], held],
        )
        with patch.object(snapshot_health, "SNAPSHOT_RETRY_DELAY_SECONDS", 0):
            with patch("live.executor.SNAPSHOT_RETRY_DELAY_SECONDS", 0):
                result = ex.log_portfolio_snapshot()

        assert result == "ok"
        history = db.get_portfolio_history()
        assert len(history) == 1
        assert abs(float(history[0][3]) - 105_669.41) < 0.01, "the good read must be the one stored"
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_healthy_snapshot_written_normally():
    from live import snapshot_health

    held = [_position("AAPL", 10, 62_534.06)]
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _snapshot_executor(
            db_path,
            account_reads=[_account(105_669.41, 43_135.35)],
            position_reads=[held],
        )
        with patch.object(snapshot_health, "SNAPSHOT_RETRY_DELAY_SECONDS", 0):
            result = ex.log_portfolio_snapshot()
        assert result == "ok"
        assert len(db.get_portfolio_history()) == 1
    finally:
        os.path.exists(db_path) and os.remove(db_path)


# --- guarded pair execution ---------------------------------------------------

def _asset(tradable=True, shortable=True, easy_to_borrow=True):
    a = MagicMock()
    a.tradable = tradable
    a.shortable = shortable
    a.easy_to_borrow = easy_to_borrow
    return a


def _pair_executor(db_path, client):
    from strategies.stat_arb import StatArbStrategy
    from live.database import Database
    from live.executor import StrategyExecutor

    db = Database(db_path)
    db.get_last_executed_signal = MagicMock(return_value=None)
    with patch.dict(os.environ, {"ALPACA_API_KEY": "x", "ALPACA_SECRET_KEY": "y"}, clear=False):
        with patch("live.executor.TradingClient", return_value=client):
            with patch("live.executor.Database", return_value=db):
                ex = StrategyExecutor(
                    StatArbStrategy(ticker_a="MCD", ticker_b="YUM"), ticker="MCD"
                )
    ex.trading_client = client
    ex.db = db
    return ex, db


def _actions(db):
    return [r["action"] if isinstance(r, dict) else r[5] for r in db.get_execution_logs()]


def test_pair_legs_both_submitted_on_success():
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.return_value = _asset()
    client.submit_order.side_effect = lambda req: MagicMock(id=f"ord-{req.symbol}")

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        a, b = ex._submit_pair_legs(
            "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL), tag="open-long"
        )
        assert a.id == "ord-MCD" and b.id == "ord-YUM"
        assert client.submit_order.call_count == 2
        # Both legs carry a client_order_id, and they differ.
        ids = [c.args[0].client_order_id for c in client.submit_order.call_args_list]
        assert all(ids) and len(set(ids)) == 2
        assert "PAIR_INTENT" in _actions(db), "intent must be recorded before submitting"
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_leg_a_is_unwound_when_leg_b_is_rejected():
    """
    The naked-position case. Leg B rejected after leg A went in must not leave
    an unhedged directional position with no record of it.
    """
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.return_value = _asset()
    submitted = []

    def _submit(req):
        submitted.append((req.symbol, req.side))
        if req.symbol == "YUM" and req.side == OrderSide.SELL:
            raise RuntimeError("insufficient margin")
        return MagicMock(id=f"ord-{req.symbol}")

    client.submit_order.side_effect = _submit
    client.cancel_order_by_id.side_effect = RuntimeError("already filled")

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        with unittest.TestCase().assertRaises(RuntimeError):
            ex._submit_pair_legs(
                "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL),
                tag="open-long",
            )

        # Leg A was flattened with the opposite side.
        assert ("MCD", OrderSide.SELL) in submitted, f"leg A not unwound: {submitted}"
        actions = _actions(db)
        assert "PAIR_LEG_FAILED" in actions
        row = [r for r in db.get_execution_logs()
               if (r["action"] if isinstance(r, dict) else r[5]) == "PAIR_LEG_FAILED"][0]
        details = row["details"] if isinstance(row, dict) else json.loads(row[7])
        assert details["leg_a_flattened"] is True
        assert details["naked_position_possible"] is False
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_unfilled_leg_a_is_cancelled_rather_than_flattened():
    """Cancelling an unfilled DAY order is cleaner than trading out of it."""
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.return_value = _asset()
    client.submit_order.side_effect = lambda req: (
        (_ for _ in ()).throw(RuntimeError("rejected")) if req.symbol == "YUM"
        else MagicMock(id="ord-MCD")
    )
    client.cancel_order_by_id.return_value = None  # cancel succeeds

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        with unittest.TestCase().assertRaises(RuntimeError):
            ex._submit_pair_legs(
                "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL),
                tag="open-long",
            )
        client.cancel_order_by_id.assert_called_once()
        row = [r for r in db.get_execution_logs()
               if (r["action"] if isinstance(r, dict) else r[5]) == "PAIR_LEG_FAILED"][0]
        details = row["details"] if isinstance(row, dict) else json.loads(row[7])
        assert details["leg_a_cancelled"] is True
        assert details["naked_position_possible"] is False
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_unshortable_leg_blocks_the_whole_pair():
    """Pre-check, so a rejection cannot arrive after the other leg is filled."""
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.side_effect = lambda t: _asset(shortable=(t != "YUM"))
    client.submit_order.side_effect = AssertionError("must not submit")

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        with unittest.TestCase().assertRaises(RuntimeError):
            ex._submit_pair_legs(
                "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL),
                tag="open-long",
            )
        assert client.submit_order.call_count == 0, "no leg may be sent"
        assert "NO_TRADE" in _actions(db)
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_naked_position_is_flagged_when_unwind_also_fails():
    """If nothing can be done, the record must say so as loudly as possible."""
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.return_value = _asset()

    def _submit(req):
        if req.symbol == "MCD" and req.side == OrderSide.BUY:
            return MagicMock(id="ord-MCD")
        raise RuntimeError("broker down")

    client.submit_order.side_effect = _submit
    client.cancel_order_by_id.side_effect = RuntimeError("already filled")

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        with unittest.TestCase().assertRaises(RuntimeError):
            ex._submit_pair_legs(
                "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL),
                tag="open-long",
            )
        row = [r for r in db.get_execution_logs()
               if (r["action"] if isinstance(r, dict) else r[5]) == "PAIR_LEG_FAILED"][0]
        details = row["details"] if isinstance(row, dict) else json.loads(row[7])
        assert details["naked_position_possible"] is True
    finally:
        os.path.exists(db_path) and os.remove(db_path)


def test_unreadable_asset_record_does_not_block_trading():
    """A metadata outage must not become a trading halt."""
    from alpaca.trading.enums import OrderSide

    client = MagicMock()
    client.get_asset.side_effect = RuntimeError("503")
    client.submit_order.side_effect = lambda req: MagicMock(id=f"ord-{req.symbol}")

    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        ex, db = _pair_executor(db_path, client)
        a, b = ex._submit_pair_legs(
            "MCD-YUM", ("MCD", 10, OrderSide.BUY), ("YUM", 12, OrderSide.SELL), tag="open-long"
        )
        assert a and b
    finally:
        os.path.exists(db_path) and os.remove(db_path)

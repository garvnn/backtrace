"""
Runs the strategy for one ticker against the paper account.

What to do is decided in trading/decision.py and how much in trading/sizing.py; the
portfolio backtest uses both. This module reads the broker, places the order, and
records what happened either way.
"""

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOrdersRequest, MarketOrderRequest

from live.alpaca_retry import with_retry, with_timeout
from live.database import Database, utc_stamp
from live.holds import entry_hold
from live.order_intents import OrderRejected
from live.order_intents import submit as submit_order_with_intent
from live.position_guard import PositionReadError, check_positions
from live.settings import DB_PATH, alpaca_keys
from live.snapshot_health import (
    EMPTY_POSITIONS_VALUE_IS_CASH,
    SNAPSHOT_RETRY_DELAY_SECONDS,
    reconcile_snapshot,
)
from trading.decision import BUY, SELL, decide
from trading.sizing import default_policy
from trading_constants import ALPACA_DATA_FEED

log = logging.getLogger(__name__)


def _resolve_feed():
    """
    Which market-data feed to request, explicitly.

    Left unset, the server picks, and it changed its pick in August 2026. The feed is a
    variable in what this project measures, so it is named here.
    """
    name = (os.getenv("ALPACA_DATA_FEED") or ALPACA_DATA_FEED or "iex").strip().lower()
    try:
        return DataFeed(name)
    except ValueError:
        log.warning("Unknown ALPACA_DATA_FEED %r; using IEX", name)
        return DataFeed.IEX


def _to_float(value):
    """Float or None. Alpaca returns these as strings, and as None before a fill."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class StrategyExecutor:
    def __init__(self, strategy, ticker='AAPL', params=None, session_budget=None,
                 sizing=None):
        self.strategy = strategy
        self.ticker = ticker
        self.params = params  # optional dict of strategy parameters, for logging
        self.session_budget = session_budget  # optional SessionBudget shared across a batch run
        # The same policy BacktestEngine sizes with, so a given (capital,
        # price) pair produces the same share count on both sides. Overridable
        # for tests; see trading/sizing.py for why this is shared at all.
        self.sizing = sizing if sizing is not None else default_policy()
        keys = alpaca_keys()
        self.trading_client = with_timeout(TradingClient(*keys, paper=True))
        self.data_client = with_timeout(StockHistoricalDataClient(*keys))
        self.db = Database(DB_PATH)

    def get_historical_data(self, days=300):
        """Daily bars for the ticker: Open, High, Low, Close, Volume, indexed by Date."""
        request = StockBarsRequest(
            symbol_or_symbols=[self.ticker],
            timeframe=TimeFrame.Day,
            # UTC, not host-local: this trades a New York market from a UTC container.
            start=datetime.now(timezone.utc) - timedelta(days=days),
            adjustment=Adjustment.ALL,
            feed=_resolve_feed(),
        )
        bars = with_retry(lambda: self.data_client.get_stock_bars(request),
                          description=f"get_stock_bars({self.ticker})")
        df = getattr(bars, "df", pd.DataFrame())
        if df.empty:
            return pd.DataFrame()
        df = df.reset_index()
        if "symbol" in df.columns:
            df = df[df["symbol"] == self.ticker]
        df = df.rename(columns={"timestamp": "Date", "open": "Open", "high": "High", "low": "Low",
                                "close": "Close", "volume": "Volume"}).set_index("Date")
        return df[["Open", "High", "Low", "Close", "Volume"]]

    def get_current_position(self, symbol=None):
        """
        Signed quantity held for a symbol (default self.ticker). 0 means flat.

        Fails closed: if Alpaca cannot be reached, this raises rather than
        returning 0. It previously swallowed every exception and reported "flat",
        which meant a 429, an expired key, or a transient 5xx looked identical to
        holding nothing - and execute_signal treats "flat" as permission to buy.
        A single failed position read could therefore open a second position on
        top of an existing one. Callers (the scheduler's per-ticker try/except)
        skip the ticker instead, which is the safe outcome.
        """
        sym = symbol if symbol is not None else self.ticker
        held = self._read_positions()
        try:
            self._check_positions(held, [sym])
        except PositionReadError:
            # Usually a read taken before the broker has marked the account at the
            # close. Ask once more before giving up on the ticker.
            time.sleep(SNAPSHOT_RETRY_DELAY_SECONDS)
            held = self._read_positions()
            self._check_positions(held, [sym])
        return held.get(sym, 0)

    def _read_positions(self):
        """{symbol: signed qty} as the broker reports it now."""
        positions = with_retry(
            self.trading_client.get_all_positions, description="get_all_positions"
        )
        return {pos.symbol: float(pos.qty) for pos in positions}

    def _check_positions(self, held, symbols=None):
        """Raise PositionReadError if a recorded holding vanished without a sell."""
        check_positions(
            self.trading_client, self.db.get_latest_snapshot(), held, symbols,
            call=lambda f: with_retry(f, description="get_orders"),
        )

    def _open_order_sides(self):
        """{'buy', 'sell'}: the sides on which this ticker has an unfilled order."""
        request = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[self.ticker])
        orders = with_retry(
            lambda: self.trading_client.get_orders(request), description="get_orders(open)"
        )
        return {getattr(o.side, "value", str(o.side)).lower() for o in orders}

    def _serialize_signal(self, signal):
        """Normalize signal value to stable string."""
        try:
            return str(int(signal))
        except Exception:
            return str(signal)

    def _log_execution_event(self, ticker, signal, action, reason, details):
        """Persist execution decision for audit/debugging."""
        self.db.log_execution(
            strategy=self.strategy.name,
            ticker=ticker,
            signal=self._serialize_signal(signal),
            action=action,
            reason=reason,
            details=details,
        )
    
    def execute_signal(self, signal, data):
        """
        Act on a signal, given what the broker says is held and on order.

        trading/decision.py decides whether to trade and trading/sizing.py how much;
        the portfolio backtest uses both. The trades table is written here but never
        read to decide anything.
        """
        current_price = float(data['Close'].iloc[-1]) if not data.empty else None
        # Orders before positions. If an order fills between the two reads it is then
        # seen twice, which is harmless; the other way round it is seen in neither,
        # and the ticker looks flat with nothing working.
        open_sides = self._open_order_sides()
        try:
            current_position = self.get_current_position()
        except PositionReadError as exc:
            log.error("Not trading %s: %s", self.ticker, exc, extra={"ticker": self.ticker})
            self._log_execution_event(
                ticker=self.ticker, signal=signal, action='NO_TRADE',
                reason='position_read_inconsistent',
                details={"error": str(exc), "price": current_price, "params": self.params},
            )
            raise
        account = with_retry(self.trading_client.get_account, description="get_account")
        # Cash, not buying_power: see trading/sizing.py.
        available_capital = float(account.cash)

        action, reason = decide(
            signal, current_position,
            open_buy="buy" in open_sides, open_sell="sell" in open_sides,
            entry_hold=entry_hold(self.ticker),
        )
        details = {
            "current_position": current_position,
            "open_orders": sorted(open_sides),
            # No longer an input to the decision. Logged so that a disagreement
            # between the trades table and the account stays visible.
            "last_executed_signal": self.db.get_last_executed_signal(self.strategy.name, self.ticker),
            "available_capital": available_capital,
            "price": current_price,
            "last_bar": str(data.index[-1])[:10] if len(data) else None,
            "params": self.params,
        }
        log.info("%s: %s (%s)", self.ticker, action, reason, extra={
            "ticker": self.ticker, "signal": self._serialize_signal(signal), "position": current_position})

        qty = None
        if action == BUY:
            # The same policy the backtest sizes with, so an identical (capital,
            # price) pair yields an identical share count on both sides. That parity
            # is asserted in tests/test_sizing.py.
            budget_left = self.session_budget.remaining if self.session_budget is not None else None
            qty = self.sizing.shares(available_capital, current_price, budget_left)
            details["max_dollar_per_stock"] = self.sizing.max_notional_per_symbol
            details["session_budget_remaining_before"] = budget_left
            if qty <= 0:
                action, reason = "NO_TRADE", "qty_zero"
        elif action == SELL:
            qty = current_position

        order = None
        if action in (BUY, SELL):
            details["qty"] = qty
            order = self._place_within_budget(action, qty, current_price, signal, details)
        self._log_execution_event(
            ticker=self.ticker, signal=signal, action=action, reason=reason, details=details,
        )
        return order

    def _place_within_budget(self, action, qty, price, signal, details):
        """
        Place the order, with its cost taken from the run's budget first.

        The budget gets it back only if the broker confirms there is no order. After any
        other failure the order may be live, and the next ticker must not spend its cash.
        """
        reserved = 0.0
        if action == BUY and self.session_budget is not None:
            reserved = self.session_budget.reserve(qty * price)
        try:
            return self._place(action, qty, price)
        except Exception as exc:
            refused = isinstance(exc, OrderRejected)
            if refused and reserved:
                self.session_budget.release(reserved)
            try:
                self._log_execution_event(
                    ticker=self.ticker, signal=signal, action="NO_TRADE" if refused else "UNCONFIRMED",
                    reason="order_rejected" if refused else "order_outcome_unknown",
                    details={**details, "attempted": action, "error": str(exc)})
            except Exception as log_exc:  # must not hide why the order failed
                log.error("Could not record the failed order: %s", log_exc)
            raise

    def _place(self, action, qty, reference_price):
        """
        Submit one market order, recorded before and after. Returns the broker's order.

        reference_price is the decision-time close, not a fill: a DAY market order
        placed after the close fills at the next open. Fills arrive later through
        live/broker_sync.py.
        """
        client_order_id = self._client_order_id(action)
        request = MarketOrderRequest(
            symbol=self.ticker,
            qty=qty,
            side=OrderSide.BUY if action == BUY else OrderSide.SELL,
            time_in_force=TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        order = submit_order_with_intent(self.db, self.trading_client, request, {
            "client_order_id": client_order_id, "strategy": self.strategy.name,
            "ticker": self.ticker, "side": action, "qty": qty, "price": reference_price,
            "params": self.params, "fill_model": self._fill_model(),
        })
        log.info("%s %s %s shares submitted", action, self.ticker, qty,
                 extra={"ticker": self.ticker, "client_order_id": client_order_id})
        return order

    def _fill_model(self):
        """
        Which fill model this order will follow: the market's state decides it.

        The backtest fills at Open[T+1] from a Close[T] signal. The 16:30 ET
        scheduler matches that, because a DAY market order submitted after the
        close queues to the next open. A manual run during market hours does
        not: it signals off an incomplete daily bar and fills in the same
        session, which the backtest cannot reproduce under any of its models.

        Returns None if the clock cannot be read - unknown, not assumed.
        """
        try:
            return "immediate_intraday" if self.trading_client.get_clock().is_open else "queued_next_open"
        except Exception as e:
            log.warning("Could not read the market clock; fill model unknown: %s", e)
            return None

    def _client_order_id(self, side):
        """
        Deterministic per (strategy, ticker, date, side) so the broker rejects a
        duplicate submission.

        Two overlapping runs can both read "flat, nothing on order". Alpaca rejecting
        a repeated client_order_id is enforced on the broker's side, which is the
        only place it can be enforced reliably.

        The date is New York's. The host's (UTC on Railway) turns over at 19:00 or
        20:00 ET, so a rerun that evening would have got a fresh id.
        """
        stamp = datetime.now(ZoneInfo("America/New_York")).strftime("%Y%m%d")
        slug = self.strategy.name.replace(" ", "-")
        return f"{slug}-{self.ticker}-{stamp}-{side}"

    def _read_account_state(self):
        """(portfolio_value, cash, positions, positions_market_value, held_count)."""
        account = with_retry(self.trading_client.get_account, description="get_account")
        raw_positions = with_retry(
            self.trading_client.get_all_positions, description="get_all_positions"
        )
        positions = {}
        market_value = 0.0
        for pos in raw_positions:
            qty = _to_float(getattr(pos, "qty", None))
            if qty is None or qty == 0:
                continue
            positions[pos.symbol] = qty
            market_value += _to_float(getattr(pos, "market_value", None)) or 0.0
        return (
            _to_float(account.portfolio_value),
            _to_float(account.cash),
            positions,
            market_value,
            len(positions),
        )

    def log_portfolio_snapshot(self, accept_vanished=False):
        """
        Record one account-level snapshot (portfolio value, cash, all positions).

        accept_vanished is for an operator who has checked that a holding really did
        leave the account; see scripts/accept_positions.py.

        Deliberately NOT called from run(). A snapshot describes the whole
        account, not one ticker, so calling it per-ticker in a batch wrote ten
        near-identical rows per trading day — inflating the table tenfold and
        making "daily" returns actually intra-run returns. Callers own the
        cadence: the scheduler snapshots once after its ticker loop.

        The reading is reconciled before it is persisted. On 2026-07-07 Alpaca
        returned portfolio_value == cash with an empty position list, sampled at
        16:30 ET before positions were marked, between two days that held six
        positions worth ~$105k. That row was written verbatim and produced a
        61% drawdown in every metric computed off the live curve, against an
        actual return of +1.65%. An equity curve is only worth what its worst
        point is worth, so a point that does not add up is not recorded.
        """
        taken_at = utc_stamp()
        value, cash, positions, market_value, held = self._read_account_state()

        ok, reason, detail = reconcile_snapshot(value, cash, market_value, held)

        # A mid-mark reading is transient: the positions are there, they just
        # have not been marked yet. One re-read a moment later resolves it, and
        # is much cheaper than losing the day's snapshot.
        if not ok or reason == EMPTY_POSITIONS_VALUE_IS_CASH:
            log.warning("Snapshot did not reconcile (%s); reading the account again", reason)
            time.sleep(SNAPSHOT_RETRY_DELAY_SECONDS)
            taken_at = utc_stamp()
            value, cash, positions, market_value, held = self._read_account_state()
            ok, reason, detail = reconcile_snapshot(value, cash, market_value, held)

        if ok:
            # "Empty again three seconds later" is not proof of a flat account: on
            # 2026-07-07 the list stayed empty for the whole run.
            try:
                self._check_positions(positions)
            except PositionReadError as exc:
                detail = {**detail, "error": str(exc)}
                ok, reason = accept_vanished, "accepted_by_operator" if accept_vanished else "positions_vanished"

        if not ok:
            # Refusing to write is the right failure here. A missing day leaves
            # a gap in a curve that is already sparse and handled; a wrong day
            # silently corrupts every metric derived from it.
            log.error("Refusing to record this snapshot: %s", reason, extra={"detail": detail})
            self._log_execution_event(
                ticker="ACCOUNT",
                signal="N/A",
                action="NO_SNAPSHOT",
                reason=reason,
                details=detail,
            )
            return None

        if reason == "accepted_by_operator":
            self._log_execution_event(ticker="ACCOUNT", signal="N/A", action="SNAPSHOT_ACCEPTED",
                                      reason=reason, details=detail)
        if reason == EMPTY_POSITIONS_VALUE_IS_CASH:
            # Flat, and the sells on record account for it. Logged because
            # the same shape is what the defect produces, and a reader
            # comparing against the previous row deserves to know which it was.
            self._log_execution_event(
                ticker="ACCOUNT",
                signal="N/A",
                action="SNAPSHOT_FLAT",
                reason=reason,
                details=detail,
            )

        self.db.log_portfolio_snapshot(
            strategy=self.strategy.name,
            portfolio_value=value,
            cash=cash,
            positions=positions,
            data_quality=reason,
            taken_at=taken_at,
        )
        return reason

    def run(self):
        """Decide and act for this ticker. Does not snapshot; see log_portfolio_snapshot."""
        data = self.get_historical_data()
        if data.empty:
            self._log_execution_event(
                ticker=self.ticker, signal="N/A", action="NO_TRADE", reason="insufficient_data",
                details={"rows": 0, "params": self.params})
            raise RuntimeError(f"no price bars for {self.ticker}")
        self.execute_signal(self.strategy.generate_signals(data).iloc[-1], data)

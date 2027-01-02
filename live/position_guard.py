"""
Refuse to act on a position read that lost something.

On 2026-07-07 at 16:30 ET Alpaca returned an empty position list, with
portfolio_value equal to cash, for at least ten seconds. The account held six
positions. The executor read that as "flat" and bought AAPL, GOOGL, UNH and XOM
a second time: about $39,600 of duplicate entries. Cash was -$6,830 three days later.

The account endpoint agreed with the empty list, so comparing the two calls cannot
catch this. What can is continuity: what the last recorded snapshot held, plus and
minus the orders filled since, is what should be there now. The fills matter: a
position opened at this morning's open is in no snapshot yet.

Only disappearance is checked. A changed but non-zero quantity (a split, a partial
fill) is not grounds to stop.

Limit: a holding that leaves the account without a sell, such as a cash merger, also
looks like a disappearance, and blocks its ticker and every snapshot. That is the
intended direction to fail in. Once someone has checked the account,
`python -m scripts.accept_positions` records it as it is.
"""

from __future__ import annotations

from datetime import timedelta

from analytics.reconciliation import norm_side, norm_symbol, parse_ts

#: Orders are fetched by submission time but matter by fill time, and a DAY order
#: can wait over a long weekend to fill.
ORDER_LOOKBACK = timedelta(days=7)


class PositionReadError(RuntimeError):
    """The broker's position list contradicts the record. Do not trade on it."""


def vanished(baseline, observed, fills):
    """
    Symbols that should be held and are absent from `observed`.

    baseline, observed: {symbol: qty}. fills: (symbol, signed qty) since the baseline,
    in time order.
    """
    expected = {norm_symbol(s): max(0.0, float(q)) for s, q in baseline.items()}
    for symbol, qty in fills:
        key = norm_symbol(symbol)
        expected[key] = max(0.0, expected.get(key, 0.0) + float(qty))
    held = {norm_symbol(s): float(q) for s, q in observed.items()}
    return sorted(s for s, q in expected.items() if q > 1e-9 and held.get(s, 0.0) == 0.0)


def _finished_at(order):
    """When an order stopped filling. filled_at can be empty on one cancelled part way."""
    for field in ("filled_at", "canceled_at", "expired_at", "updated_at"):
        when = getattr(order, field, None)
        if when:
            return parse_ts(str(when))
    return None


def fills_since(client, symbols, since, call=lambda f: f()):
    """[(symbol, signed qty)] of orders that filled after `since`, in time order."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    request = GetOrdersRequest(status=QueryOrderStatus.ALL, symbols=symbols,
                               after=since - ORDER_LOOKBACK, limit=500)
    out = []
    for o in call(lambda: client.get_orders(request)):
        qty, when = float(o.filled_qty or 0), _finished_at(o)
        if qty > 0 and when and when > since:
            side = norm_side(getattr(o.side, "value", o.side))
            out.append((when, norm_symbol(o.symbol), qty if side == "buy" else -qty))
    return [(symbol, qty) for _, symbol, qty in sorted(out)]


def check_positions(client, snapshot, observed, symbols=None, call=lambda f: f()):
    """
    Raise PositionReadError if `observed` is missing something that should be held.

    snapshot is the latest recorded {"timestamp", "positions"}, or None when there is
    nothing to compare with. symbols limits the check to those tickers; the broker is
    then only asked for orders if one of them reads as zero.
    """
    if not snapshot:
        return
    baseline = snapshot["positions"] or {}
    if symbols is not None:
        wanted = {norm_symbol(s) for s in symbols}
        held = {norm_symbol(s) for s, q in observed.items() if float(q) != 0}
        if wanted <= held:
            return
        baseline = {s: q for s, q in baseline.items() if norm_symbol(s) in wanted}
    missing = vanished(baseline, observed, fills_since(
        client, None if symbols is None else list(symbols), parse_ts(snapshot["timestamp"]), call))
    if missing:
        raise PositionReadError(
            f"{', '.join(missing)} should be held, going by the snapshot of {snapshot['timestamp']} "
            "and the orders filled since, but the broker's position list does not have it")

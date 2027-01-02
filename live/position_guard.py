"""
Refuse to act on a position read that lost something.

On 2026-07-07 at 16:30 ET Alpaca returned an empty position list, with
portfolio_value equal to cash, for at least ten seconds. The account held six
positions. The executor read that as "flat" and bought AAPL, GOOGL, UNH and XOM
a second time: about $39,600 of duplicate entries. Cash was -$6,830 three days later.

The account endpoint agreed with the empty list, so comparing the two calls cannot
catch this. What can is continuity: a holding in the last recorded snapshot is
still there unless a sell filled since.

Only disappearance is checked. A changed but non-zero quantity (a split, a partial
fill) is not grounds to stop.

Limit: a holding that leaves the account without a sell, such as a cash merger, also
looks like a disappearance. Its ticker then stays blocked until someone records a
new snapshot by hand. That is the intended direction to fail in.
"""

from __future__ import annotations

from datetime import timedelta

from analytics.reconciliation import norm_side, norm_symbol, parse_ts

#: Orders are fetched by submission time but matter by fill time, and a DAY order
#: can wait over a long weekend to fill.
ORDER_LOOKBACK = timedelta(days=7)


class PositionReadError(RuntimeError):
    """The broker's position list contradicts the record. Do not trade on it."""


def unexplained_absences(baseline, observed, sells_since):
    """
    Symbols held in `baseline`, absent from `observed`, that no sell explains.

    baseline, observed: {symbol: qty}. sells_since: {symbol: qty filled}.
    """
    obs = {norm_symbol(s): float(q) for s, q in observed.items()}
    sold = {norm_symbol(s): float(q) for s, q in sells_since.items()}
    return sorted(
        norm_symbol(s) for s, q in baseline.items()
        if float(q) > 0 and obs.get(norm_symbol(s), 0.0) == 0.0
        and sold.get(norm_symbol(s), 0.0) < float(q) - 1e-9
    )


def sells_filled_since(client, symbols, since, call=lambda f: f()):
    """{symbol: qty} sold in orders that filled after `since`."""
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest

    request = GetOrdersRequest(status=QueryOrderStatus.ALL, symbols=list(symbols),
                               after=since - ORDER_LOOKBACK, limit=500)
    sold = {}
    for o in call(lambda: client.get_orders(request)):
        side = norm_side(getattr(o.side, "value", o.side))
        if side != "sell" or not o.filled_at or parse_ts(str(o.filled_at)) <= since:
            continue
        key = norm_symbol(o.symbol)
        sold[key] = sold.get(key, 0.0) + float(o.filled_qty or 0)
    return sold


def check_positions(client, snapshot, observed, symbols=None, call=lambda f: f()):
    """
    Raise PositionReadError if `observed` lost a holding without a sell.

    snapshot is the latest recorded {"timestamp", "positions"}, or None when there
    is nothing to compare with. symbols limits the check to those tickers. The
    broker is only asked for orders when something is actually missing.
    """
    if not snapshot:
        return
    wanted = None if symbols is None else {norm_symbol(s) for s in symbols}
    baseline = {s: q for s, q in (snapshot["positions"] or {}).items()
                if wanted is None or norm_symbol(s) in wanted}
    missing = unexplained_absences(baseline, observed, {})
    if not missing:
        return
    sold = sells_filled_since(client, missing, parse_ts(snapshot["timestamp"]), call)
    missing = unexplained_absences({s: q for s, q in baseline.items()
                                    if norm_symbol(s) in missing}, observed, sold)
    if missing:
        raise PositionReadError(
            f"{', '.join(missing)} held at {snapshot['timestamp']} but absent from the broker's "
            "position list, with no sell filled since")

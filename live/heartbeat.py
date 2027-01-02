"""
What the scheduler's process reports every few minutes: that it is alive, and the account.

The API reads both from the database. So it needs no broker keys, one visitor cannot use
up the broker's rate limit, and a dead scheduler shows as a reading that has stopped changing.
"""

import logging

from live.alpaca_retry import with_retry
from live.position_guard import PositionReadError, check_positions
from live.snapshot_health import reconcile_snapshot

log = logging.getLogger(__name__)

EVERY_MINUTES = 5


def _number(value):
    return None if value is None else float(value)


def read_account(client, db):
    """
    The account now, or an exception if the reading contradicts itself or the record.

    The same two checks a daily snapshot has to pass: the value adds up, and nothing that
    should be held is missing.
    """
    account = with_retry(client.get_account, description="get_account")
    held = [p for p in with_retry(client.get_all_positions, description="get_all_positions")
            if float(p.qty) != 0]
    value, cash = float(account.portfolio_value), float(account.cash)
    ok, reason, _ = reconcile_snapshot(value, cash, sum(float(p.market_value or 0) for p in held), len(held))
    if not ok:
        raise PositionReadError(f"the account's value does not match what it holds ({reason})")
    check_positions(client, db.get_latest_snapshot(), {p.symbol: float(p.qty) for p in held},
                    call=lambda f: with_retry(f, description="get_orders"))
    return {
        "value": value, "cash": cash,
        "positions": [{
            "ticker": p.symbol, "qty": float(p.qty), "market_value": _number(p.market_value),
            "price": _number(getattr(p, "current_price", None)),
            "entry_price": _number(getattr(p, "avg_entry_price", None)),
            "unrealized": _number(getattr(p, "unrealized_pl", None)),
        } for p in sorted(held, key=lambda p: -float(p.market_value or 0))],
    }


def beat(client, db):
    """Write one heartbeat. A failed account read is part of the report, not a crash."""
    previous = (db.get_status("scheduler") or {}).get("payload", {})
    report = {"first_seen": previous.get("first_seen"), "account_error": None, "failed_reads": 0}
    try:
        db.set_status("account", read_account(client, db))
    except Exception as exc:
        report["account_error"] = str(exc)
        report["failed_reads"] = previous.get("failed_reads", 0) + 1
        log.warning("Account reading failed: %s", exc)
    if not report["first_seen"]:
        from live.database import utc_stamp
        report["first_seen"] = utc_stamp()
    db.set_status("scheduler", report)
    return report

"""
Place an order so that a crash cannot lose it.

Submitting to the broker and writing the trades row are two systems, and no
transaction spans both. Before this module the order was submitted first and recorded
second, so three failures left a real order with no record:

  - the process died, or the database write failed, between the two;
  - the first attempt timed out after Alpaca had accepted it, the retry was rejected
    as a duplicate client_order_id, and that rejection was raised as a failure;
  - every attempt got a 5xx, though one had been accepted.

So no error is believed on its own, not even a refusal: a retry can be refused because
the first attempt was accepted and used the cash. The broker is asked by id every time.

So the intent is written first, under its deterministic client_order_id:

    pending -> submitted      the broker has it; the trades row is written in the
                              same transaction
    pending -> rejected       the broker said no
    pending -> not_submitted  recovery found the broker never received it

A pending intent means "unknown", and only the broker can settle it:
recover_intents() asks by client_order_id at the start of every run. It never
submits anything, because by then the decision is a day old.
"""

from __future__ import annotations

from live.alpaca_retry import status_code_of, with_retry


class OrderRejected(RuntimeError):
    """The broker refused the order and confirms it has none. No cash is committed."""


def _wire(value):
    return getattr(value, "value", str(value))


def is_duplicate_order_error(exc):
    """Did Alpaca refuse this because the client_order_id was already used?"""
    return status_code_of(exc) == 422 and "client_order_id" in str(exc).lower()


def _is_refusal(exc):
    """Did the broker decide against it, as opposed to failing to answer?"""
    code = status_code_of(exc)
    return code is not None and 400 <= code < 500 and code not in (408, 429)


def find_order(client, client_order_id):
    """The broker's order for this id, or None if it has none. Other errors raise."""
    try:
        return with_retry(lambda: client.get_order_by_client_id(client_order_id),
                          description=f"get_order_by_client_id({client_order_id})")
    except Exception as exc:
        if status_code_of(exc) == 404:
            return None
        raise


def _matches(order, intent):
    return (_wire(order.side).lower() == intent["side"].lower()
            and str(order.symbol).upper() == intent["ticker"].upper())


def submit(db, client, order_request, intent):
    """
    Record the intent, submit, then record the trade. Returns the broker's order.

    intent: strategy, ticker, side, qty, price, params, fill_model, client_order_id.
    Raises OrderRejected if the broker has no order and will not take one. Any other
    exception means the outcome is unknown: the order may be live, and the intent stays
    pending for recover_intents().
    """
    coid = intent["client_order_id"]
    previous = db.record_intent(**intent)
    try:
        order = with_retry(lambda: client.submit_order(order_request),
                           description=f"submit_order({intent['side']} {intent['ticker']})")
    except Exception as exc:
        if is_duplicate_order_error(exc) and previous == "submitted":
            # A second order today, not a lost first one: the id did its job.
            raise OrderRejected(str(exc)) from exc
        order = find_order(client, coid)
        if order is None:
            if not _is_refusal(exc):
                raise
            db.close_intent(coid, "rejected", str(exc))
            raise OrderRejected(str(exc)) from exc
        if not _matches(order, intent):
            db.close_intent(coid, "rejected", f"client_order_id belongs to another order: {order.id}")
            raise OrderRejected(f"{coid} belongs to another order") from exc
    _confirm(db, coid, order)
    return order


def _confirm(db, coid, order, **kw):
    # The size comes from the order: an overlapping run may have rewritten the intent.
    db.confirm_intent(coid, str(order.id), _wire(order.status), qty=float(order.qty), **kw)


def recover_intents(db, client, log=print):
    """
    Settle intents a previous run left pending. Returns [(client_order_id, outcome)].

    A recovered trade is labelled record_source='recovered' and keeps the time of
    the original decision.
    """
    outcomes = []
    for intent in db.pending_intents():
        coid = intent["client_order_id"]
        try:
            order = find_order(client, coid)
        except Exception as exc:  # leave it pending; the next run asks again
            log(f"Could not check pending order {coid}: {exc}")
            outcomes.append((coid, "pending"))
            continue
        if order is None:
            db.close_intent(coid, "not_submitted", "broker has no such order")
            outcomes.append((coid, "not_submitted"))
        elif not _matches(order, intent):
            db.close_intent(coid, "rejected", f"client_order_id belongs to another order: {order.id}")
            outcomes.append((coid, "rejected"))
        else:
            _confirm(db, coid, order, record_source="recovered")
            outcomes.append((coid, "recovered"))
        log(f"Pending order {coid}: {outcomes[-1][1]}")
    return outcomes

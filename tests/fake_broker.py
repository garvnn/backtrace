"""
A stateful stand-in for Alpaca's trading client, with faults that can be switched on.

It enforces the two broker behaviours the executor relies on: a client_order_id can
be used once, and an accepted order stays accepted whatever the caller heard back.
"""

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from alpaca.common.exceptions import APIError


def api_error(status, message):
    http = SimpleNamespace(response=SimpleNamespace(status_code=status), request=None)
    return APIError(json.dumps({"code": status * 100000, "message": message}), http)


class FakeBroker:
    def __init__(self, positions=None, cash=100_000.0, price=100.0):
        self.positions = dict(positions or {})
        self.cash = cash
        self.price = price
        self.orders = []
        self.calls = []
        # Faults. Each list is consumed one entry per call; None means "behave".
        self.position_reads = []   # a dict to return instead of the truth
        self.submit_faults = []    # ("before"|"after", exception)
        self.fill_during_read = []  # an order that fills just after positions are read

    def get_account(self):
        self.calls.append("account")
        value = self.cash + sum(q * self.price for q in self.positions.values())
        return SimpleNamespace(cash=str(self.cash), portfolio_value=str(value))

    def get_all_positions(self):
        self.calls.append("positions")
        override = self.position_reads.pop(0) if self.position_reads else None
        held = dict(self.positions) if override is None else override
        if self.fill_during_read:
            self.fill(self.fill_during_read.pop())
        return [SimpleNamespace(symbol=s, qty=str(q), market_value=str(q * self.price))
                for s, q in held.items()]

    def get_clock(self):
        return SimpleNamespace(is_open=False)

    def get_orders(self, request):
        self.calls.append("orders")
        status = getattr(request.status, "value", request.status)
        side = getattr(request.side, "value", request.side)
        return [o for o in self.orders
                if (not request.symbols or o.symbol in request.symbols)
                and (not side or getattr(o.side, "value", o.side) == side)
                and (status == "all" or o.status == "accepted")]

    def get_order_by_client_id(self, client_id):
        for o in self.orders:
            if o.client_order_id == client_id:
                return o
        raise api_error(404, "order not found")

    def submit_order(self, req):
        self.calls.append("submit")
        when, exc = self.submit_faults.pop(0) if self.submit_faults else (None, None)
        if when == "before":
            raise exc
        if any(o.client_order_id == req.client_order_id for o in self.orders):
            raise api_error(422, "client_order_id must be unique")
        order = SimpleNamespace(
            id=f"order-{len(self.orders) + 1}", client_order_id=req.client_order_id,
            symbol=req.symbol, side=req.side, qty=req.qty, status="accepted",
            filled_qty=None, filled_at=None)
        self.orders.append(order)
        if when == "after":
            raise exc
        return order

    def next_day(self):
        """Yesterday's ids are no longer today's."""
        for i, o in enumerate(self.orders):
            o.client_order_id = f"old-{i}-{o.client_order_id}"

    def fill(self, order, at=None):
        sign = 1 if getattr(order.side, "value", order.side) == "buy" else -1
        held = self.positions.get(order.symbol, 0) + sign * float(order.qty)
        self.positions[order.symbol] = held
        if held == 0:
            del self.positions[order.symbol]
        self.cash -= sign * float(order.qty) * self.price
        order.status, order.filled_qty = "filled", order.qty
        order.filled_at = at or datetime.now(timezone.utc)

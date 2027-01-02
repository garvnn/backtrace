"""
A stateful stand-in for Alpaca's trading client, with faults that can be switched on.

It enforces the two broker behaviours the executor relies on: a client_order_id can
be used once, and an accepted order stays accepted whatever the caller heard back.
"""

import json
from datetime import datetime, time, timezone
from types import SimpleNamespace

import requests
from alpaca.common.exceptions import APIError


def api_error(status, message):
    http = SimpleNamespace(response=SimpleNamespace(status_code=status), request=None)
    return APIError(json.dumps({"code": status * 100000, "message": message}), http)


class Order(SimpleNamespace):
    def model_dump(self, mode=None):
        out = {k: getattr(v, "value", v) for k, v in vars(self).items()}
        for key in ("created_at", "submitted_at", "filled_at"):
            out[key] = out[key].isoformat() if out[key] else None
        return {**out, "qty": str(out["qty"])}


class FakeBroker:
    def __init__(self, positions=None, cash=100_000.0, price=100.0):
        self._session = requests.Session()
        self.positions = dict(positions or {})
        self.cash = cash
        self.price = price
        self.orders = []
        self.activities = []
        self.calls = []
        # Faults. Each list is consumed one entry per call; None means "behave".
        self.position_reads = []   # a dict to return instead of the truth
        self.submit_faults = []    # ("before"|"after", exception)
        self.closed_dates = set()  # "2026-12-25": no session that day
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

    def get_calendar(self, request):
        # Every day is a session unless a test says otherwise. Most tests run "today", and
        # must not fail because today is a Saturday.
        day = request.start
        if str(day) in self.closed_dates:
            return []
        return [SimpleNamespace(date=day, open=time(9, 30), close=time(16, 0))]

    def get(self, path, params):
        assert path == "/account/activities"
        return [] if params.get("page_token") else list(self.activities)

    def get_orders(self, request):
        self.calls.append("orders")
        status = getattr(request.status, "value", request.status)
        side = getattr(request.side, "value", request.side)
        return [o for o in self.orders
                if (not request.symbols or o.symbol in request.symbols)
                and (not side or getattr(o.side, "value", o.side) == side)
                and (not request.after or request.direction != "asc"
                     or o.submitted_at.timestamp() > request.after.timestamp())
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
        now = datetime.now(timezone.utc)
        order = Order(
            id=f"order-{len(self.orders) + 1}", client_order_id=req.client_order_id,
            symbol=req.symbol, side=req.side, qty=req.qty, status="accepted",
            created_at=now, submitted_at=now, filled_qty=None, filled_avg_price=None, filled_at=None)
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
        order.status, order.filled_qty, order.filled_avg_price = "filled", order.qty, self.price
        order.filled_at = at or datetime.now(timezone.utc)
        self.activities.append({
            "id": f"fill-{order.id}", "activity_type": "FILL", "order_id": order.id, "symbol": order.symbol,
            "side": getattr(order.side, "value", order.side), "qty": str(order.qty), "price": str(self.price),
            "transaction_time": order.filled_at.isoformat()})

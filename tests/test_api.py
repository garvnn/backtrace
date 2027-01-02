"""
The public API: what it returns, and what it will not do.
"""

import json
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from live import api, views
from live.database import Database, utc_stamp
from live.migrations import connect

ROUTES = ["/", "/health", "/account", "/divergence", "/orders", "/reconciliation",
          "/runs", "/execution-logs", "/trades", "/portfolio-history"]


@pytest.fixture
def db(tmp_path, monkeypatch):
    database = Database(str(tmp_path / "api.db"))
    monkeypatch.setattr(api, "db", database)
    return database


@pytest.fixture
def client(db):
    return TestClient(api.app, raise_server_exceptions=False)


def _snapshot(db, when, value, cash=100.0, positions=None, quality="ok"):
    held = {"AAPL": 1} if positions is None else positions
    db.log_portfolio_snapshot("Momentum", value, cash, held, quality, taken_at=when)


# --------------------------------------------------------------- what it returns

@pytest.mark.parametrize("path", ROUTES)
def test_every_route_answers_on_an_empty_database(client, path):
    """A new deployment shows an empty page, not an error."""
    response = client.get(path)
    assert response.status_code == (503 if path == "/health" else 200), response.text
    response.json()


def test_health_is_503_when_failing_and_200_otherwise(client, db):
    assert client.get("/health").status_code == 503  # the scheduler has never reported
    db.set_status("account", {"value": 1.0, "cash": 1.0, "positions": []})
    db.set_status("scheduler", {"first_seen": utc_stamp(), "account_error": None, "failed_reads": 0})
    response = client.get("/health")
    assert (response.status_code, response.json()["status"]) == (200, "ok")


def test_account_is_the_scheduler_s_reading_and_falls_back_to_a_snapshot(client, db):
    _snapshot(db, "2026-12-22T21:30:00", 110.0, cash=10.0)
    assert client.get("/account").json()["source"] == "snapshot"
    db.set_status("account", {"value": 120.0, "cash": 10.0, "positions": []})
    account = client.get("/account").json()
    assert (account["source"], account["value"]) == ("broker", 120.0)
    assert account["as_of"].endswith("Z")
    assert [h["ticker"] for h in account["holds"]] == ["META"]


def test_a_defective_snapshot_is_not_shown_and_not_hidden(client, db):
    _snapshot(db, "2026-07-06T20:30:00", 90_000.0, cash=40_000.0)
    # The July 7 defect: the value is only the cash, and no holdings were returned.
    _snapshot(db, "2026-07-07T20:30:00", 40_000.0, cash=40_000.0, positions={}, quality=None)
    assert client.get("/account").json()["value"] == 90_000.0
    assert len(client.get("/portfolio-history").json()["history"]) == 2, "the raw table leaves nothing out"


def test_orders_show_where_each_part_came_from_and_list_the_untracked(client, db):
    _snapshot(db, "2026-03-17T17:50:00", 100_000.0)
    db.log_trade("Momentum", "NVDA", "BUY", 54, price=181.93, order_id="known", status="OrderStatus.ACCEPTED")
    with connect(db.db_path) as conn:
        conn.executemany(
            "INSERT INTO broker_orders VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(name, name, symbol, "buy", qty, qty, price, "filled", placed + "T22:00:00Z", filled + "T13:30:00Z", "t")
             for name, symbol, qty, price, placed, filled in (
                 ("known", "NVDA", 54, 181.41, "2026-03-17", "2026-03-18"),
                 ("stray", "BRK/B", 1, 400.0, "2026-04-01", "2026-04-02"),
                 ("before", "TQQQ", 1, 50.0, "2026-03-01", "2026-03-02"))])
    conn.close()
    body = client.get("/orders").json()
    rows = {r["ticker"]: r for r in body["orders"]}
    assert body["total"] == 2 and "TQQQ" not in rows, "orders from before the record are not its business"
    assert rows["NVDA"]["row_source"] is None and rows["NVDA"]["status"] == "accepted"
    stray = next(r for t, r in rows.items() if t.startswith("BRK"))
    assert (stray["row_source"], stray["decision_price"], stray["note"]) == ("broker_only", None, "Not explained")


@pytest.mark.parametrize("fill_recorded, price_source, expected", [
    ("2026-12-08T21:30:05", None, False),            # by that evening's run, as every fill is
    ("2026-12-11T21:30:05", None, False),            # a few days on: a run or two was missed
    ("2027-01-04T21:30:05", None, True),             # by a repair
    ("2026-12-08T21:30:05", "decision_log", True),
])
def test_only_a_repaired_order_is_marked_as_completed_later(db, fill_recorded, price_source, expected):
    trade = {"price_source": price_source, "fill_source": "broker_sync", "filled_at": "2026-12-08T14:30:00",
             "reconciled_at": fill_recorded}
    assert views._completed_later(trade) is expected
    assert views._completed_later({**trade, "price_source": None, "filled_at": None, "fill_source": None}) is False


def test_divergence_is_the_published_study(client):
    from live.settings import DIVERGENCE_JSON
    with open(DIVERGENCE_JSON) as f:
        assert client.get("/divergence").json() == json.load(f)


# -------------------------------------------------------------- what it will not do

def test_every_route_is_read_only():
    methods = {m for route in api.app.routes for m in getattr(route, "methods", ())}
    assert methods <= {"GET", "HEAD"}


@pytest.mark.parametrize("method, path", [
    ("POST", "/run-executor"), ("DELETE", "/trades/1"), ("POST", "/backtest"), ("POST", "/orders")])
def test_the_old_write_and_compute_routes_are_gone(client, method, path):
    assert client.request(method, path, json={}).status_code in (404, 405)


def test_the_api_process_never_loads_the_broker_library():
    """It could not place an order if it were taken over: no client, and no code that makes one."""
    code = ("import sys, live.api; "
            "bad = [m for m in sys.modules if m.split('.')[0] in ('alpaca', 'yfinance') "
            "or m in ('live.executor', 'live.scheduler')]; sys.exit(str(bad) if bad else 0)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("query", [
    "/orders?limit=0", "/orders?limit=100000", "/orders?limit=x", "/runs?limit=-1",
    "/execution-logs?limit=1001", "/execution-logs?ticker=../../etc/passwd",
    "/execution-logs?ticker=A'%20OR%201=1--", "/execution-logs?ticker=" + "A" * 50])
def test_input_out_of_bounds_is_refused(client, query):
    assert client.get(query).status_code == 422


def test_a_valid_ticker_is_accepted_in_either_case(client, db):
    db.log_execution("Momentum", "BRK.B", "1", "NO_TRADE", "test")
    assert len(client.get("/execution-logs?ticker=brk.b").json()["execution_logs"]) == 1


def test_an_internal_error_gives_a_reference_and_no_details(client, monkeypatch, caplog):
    def fail(db):
        raise RuntimeError("could not open /data/trading.db with key PKSECRET")
    monkeypatch.setattr(views, "account", fail)
    response = client.get("/account", headers={"Origin": "http://localhost:3000"})
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000", "a browser would hide it"
    assert set(response.json()) == {"detail", "reference"}
    assert "trading.db" not in response.text and "PKSECRET" not in response.text
    assert any("PKSECRET" in str(r.exc_info) for r in caplog.records), "the log has the details"


def test_only_the_dashboard_s_origin_may_read_it_from_a_browser(client):
    ours = client.get("/", headers={"Origin": "https://backtrace-alpha.vercel.app"})
    assert ours.headers["access-control-allow-origin"] == "https://backtrace-alpha.vercel.app"
    other = client.get("/", headers={"Origin": "https://example.com"})
    assert "access-control-allow-origin" not in other.headers


def test_responses_are_not_sniffed_and_live_ones_not_cached(client):
    assert client.get("/account").headers["x-content-type-options"] == "nosniff"
    assert client.get("/account").headers["cache-control"] == "no-store"
    assert "max-age" in client.get("/divergence").headers["cache-control"]

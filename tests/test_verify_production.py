"""The check run against production after a deploy has to be able to fail."""

import copy

import pytest
from fastapi.testclient import TestClient

from live import api
from live.database import Database, utc_stamp
from live.migrations import connect
from scripts import verify_production


@pytest.fixture
def deployed(tmp_path, monkeypatch):
    """A working service, and the export of its records taken before the deploy."""
    db = Database(str(tmp_path / "service.db"))
    monkeypatch.setattr(api, "db", db)
    monkeypatch.setenv("STARTED_BY", "start.sh")
    db.set_status("account", {"value": 1.0, "cash": 1.0, "positions": []})
    db.set_status("scheduler", {"first_seen": utc_stamp(), "account_error": None, "failed_reads": 0})
    db.log_trade("Momentum", "AAPL", "BUY", 1, price=100.0, order_id="a")
    db.log_portfolio_snapshot("Momentum", 110.0, 10.0, {"AAPL": 1}, "ok", taken_at="2026-12-22T21:30:00")
    db.log_execution("Momentum", "AAPL", 1, "BUY", "entry_buy_signal")
    client = TestClient(api.app, raise_server_exceptions=False)

    def read(url):
        response = client.get(url.removeprefix("http://service"))
        return response.status_code, response.json()

    monkeypatch.setattr(verify_production, "read", read)
    monkeypatch.setattr(verify_production, "fetch_execution_logs",
                        lambda base, trades: read(f"{base}/execution-logs")[1]["execution_logs"])
    snapshots = [{k: v for k, v in row.items() if k != "id"}  # as the version in production returns them
                 for row in read("http://service/portfolio-history")[1]["history"]]
    export = {"railway_trades.json": read("http://service/trades")[1]["trades"],
              "railway_snapshots.json": snapshots,
              "railway_execution_logs.json": read("http://service/execution-logs")[1]["execution_logs"]}
    return db, export


def _failures(monkeypatch, export):
    monkeypatch.setattr(verify_production, "load_export", lambda path: ({}, export))
    return [text for passed, text in verify_production.verify("http://service", "unused") if passed is False]


def test_a_working_service_passes(deployed, monkeypatch):
    assert _failures(monkeypatch, deployed[1]) == []


@pytest.mark.parametrize("name, column, value", [
    ("railway_trades.json", "price", 101.0),
    ("railway_snapshots.json", "cash", 11.0),
    ("railway_execution_logs.json", "reason", "exit_sell_signal"),
])
def test_a_changed_record_fails(deployed, monkeypatch, name, column, value):
    export = copy.deepcopy(deployed[1])
    export[name][0][column] = value
    assert "Changed" in _failures(monkeypatch, export)[0]


@pytest.mark.parametrize("name", ["railway_trades.json", "railway_snapshots.json", "railway_execution_logs.json"])
def test_a_missing_record_fails(deployed, monkeypatch, name):
    export = copy.deepcopy(deployed[1])
    lost = export[name][0]
    export[name].append({**lost, "id": 999, "timestamp": "2026-01-01T00:00:00"})
    assert "Changed" in _failures(monkeypatch, export)[0]


def test_an_old_start_command_fails(deployed, monkeypatch):
    """It is set by hand on the host, and the site looks the same without it."""
    monkeypatch.delenv("STARTED_BY")
    assert "start command has to be changed" in _failures(monkeypatch, deployed[1])[0]


def test_a_dead_scheduler_fails(deployed, monkeypatch):
    db, export = deployed
    conn = connect(db.db_path)
    conn.execute("UPDATE service_status SET updated_at = '2026-01-01T00:00:00' WHERE name = 'scheduler'")
    conn.commit()
    conn.close()
    assert "/health answers 503" in _failures(monkeypatch, export)[0]

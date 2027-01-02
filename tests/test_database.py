"""
The record store: what goes in comes out, history cannot be rewritten, an old database
upgrades without losing anything, and two processes can use it at once.
"""

import os
import sqlite3
import subprocess
import sys
import textwrap
import threading

import pytest

from live import migrations
from live.database import Database
from live.migrations import LATEST, RECORDS, connect, migrate


def _one_of_each(db):
    """A row in every table that holds history."""
    db.log_trade("Momentum", "BRK.B", "BUY", 10, price=150.0, order_id="o1", params={"lookback_period": 120})
    db.log_portfolio_snapshot("Momentum", 105_000.0, 50_000.0, {"BRK.B": 10}, data_quality="ok")
    db.log_execution("Momentum", "BRK.B", "1", "BUY", "order_submitted", {"price": 150.0})
    db.record_intent("id-1", "Momentum", "BRK.B", "BUY", 10, 150.0)
    db.start_run("2026-12-24", "scheduled")
    with connect(db.db_path) as conn:
        conn.execute("INSERT INTO broker_orders (order_id, symbol, side, qty, status, synced_at) "
                     "VALUES ('o1','BRK.B','buy',10,'accepted','t')")
        conn.execute("INSERT INTO broker_executions VALUES ('e1','o1','BRK.B','buy',10,151.0,'t','t')")
        conn.execute("INSERT INTO broker_cash_activities VALUES ('c1','DIV',1.5,'BRK.B','t','d','t')")
    conn.close()


def test_records_round_trip(db):
    _one_of_each(db)
    trade, = db.get_all_trades("Momentum")
    assert (trade["ticker"], trade["qty"], trade["price"], trade["params"]) == \
        ("BRK.B", 10, 150.0, {"lookback_period": 120})
    snapshot, = db.get_portfolio_history()
    assert (snapshot["portfolio_value"], snapshot["positions"], snapshot["data_quality"]) == \
        (105_000.0, {"BRK.B": 10}, "ok")
    decision, = db.get_execution_logs(ticker="BRK.B")
    assert (decision["reason"], decision["details"]) == ("order_submitted", {"price": 150.0})
    assert db.get_execution_logs(ticker="AAPL") == []


# ------------------------------------------------------------------ append-only

@pytest.mark.parametrize("table", RECORDS)
def test_no_record_can_be_deleted(db, table):
    _one_of_each(db)
    conn = connect(db.db_path)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute(f"DELETE FROM {table}")
    assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1
    conn.close()


@pytest.mark.parametrize("sql", [
    "UPDATE portfolio_snapshots SET portfolio_value = 1",
    "UPDATE execution_logs SET reason = 'x'",
    "UPDATE broker_executions SET price = 1",
    "UPDATE broker_cash_activities SET net_amount = 1",
    "UPDATE trades SET qty = 1",
    "UPDATE trades SET price = NULL",
    "UPDATE trades SET side = 'SELL'",
])
def test_no_recorded_value_can_be_overwritten(db, sql):
    _one_of_each(db)
    conn = connect(db.db_path)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)
    conn.close()


def test_an_empty_field_can_be_filled_once(db):
    """How a fill price arrives. A second, different one is refused."""
    _one_of_each(db)
    with connect(db.db_path) as conn:
        conn.execute("UPDATE trades SET filled_avg_price = 151.0, status = 'filled'")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE trades SET filled_avg_price = 999.0")
    conn.close()
    assert db.get_all_trades()[0]["filled_avg_price"] == 151.0


def test_one_broker_order_cannot_become_two_trades(db):
    db.log_trade("Momentum", "AAPL", "BUY", 1, order_id="same")
    with pytest.raises(sqlite3.IntegrityError):
        db.log_trade("Momentum", "AAPL", "BUY", 1, order_id="same")
    db.log_trade("Momentum", "AAPL", "BUY", 1)  # no order id: nothing to compare
    db.log_trade("Momentum", "AAPL", "BUY", 1)


# ------------------------------------------------------------------- migrations

def _database_from_march(path):
    """The first schema this project deployed, with a row in it."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE trades (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
            strategy TEXT NOT NULL, ticker TEXT NOT NULL, side TEXT NOT NULL, qty REAL NOT NULL,
            price REAL, order_id TEXT, status TEXT);
        CREATE TABLE portfolio_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
            strategy TEXT NOT NULL, portfolio_value REAL NOT NULL, cash REAL NOT NULL, positions TEXT);
        CREATE TABLE pair_trades (id INTEGER PRIMARY KEY, note TEXT);
        INSERT INTO trades (timestamp, strategy, ticker, side, qty, price, order_id, status)
            VALUES ('2026-03-18T20:30:00', 'Momentum', 'NVDA', 'BUY', 54, 181.93, 'abc', 'ACCEPTED');
        INSERT INTO pair_trades VALUES (1, 'kept');
    """)
    conn.commit()
    conn.close()


def test_an_old_database_upgrades_with_its_rows_and_leaves_a_copy(tmp_path):
    path = str(tmp_path / "old.db")
    _database_from_march(path)
    assert migrate(path) == list(range(1, LATEST + 1))
    trade, = Database(path).get_all_trades()
    assert (trade["id"], trade["qty"], trade["price"], trade["fill_source"]) == (1, 54, 181.93, None)
    conn = connect(path)
    assert conn.execute("SELECT note FROM pair_trades").fetchone()[0] == "kept", "unused tables are left alone"
    conn.close()
    backup = sqlite3.connect(path + ".v0.bak")
    assert backup.execute("PRAGMA user_version").fetchone()[0] == 0
    assert backup.execute("SELECT qty FROM trades").fetchall() == [(54,)]
    backup.close()


def test_migrating_twice_does_nothing(tmp_path):
    path = str(tmp_path / "old.db")
    _database_from_march(path)
    migrate(path)
    taken = os.path.getmtime(path + ".v0.bak")
    assert migrate(path) == []
    assert os.path.getmtime(path + ".v0.bak") == taken


def test_a_failed_migration_changes_nothing(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    _database_from_march(path)

    def broken(conn):
        conn.execute("ALTER TABLE trades ADD COLUMN half_done TEXT")
        raise RuntimeError("disk full")
    monkeypatch.setattr(migrations, "MIGRATIONS", (*migrations.MIGRATIONS[:2], broken))
    with pytest.raises(RuntimeError):
        migrate(path)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    columns = {r[1] for r in conn.execute("PRAGMA table_info(trades)")}
    assert "half_done" not in columns and "filled_at" not in columns
    conn.close()


def test_the_copy_is_from_the_attempt_that_succeeded(tmp_path, monkeypatch):
    """After a failed migration the old version runs on and adds records."""
    path = str(tmp_path / "old.db")
    _database_from_march(path)
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "MIGRATIONS", (lambda conn: 1 / 0,))
        patch.setattr(migrations, "LATEST", 1)
        with pytest.raises(ZeroDivisionError):
            migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO trades (timestamp, strategy, ticker, side, qty) "
                 "VALUES ('2026-03-19T20:30:00', 'Momentum', 'AAPL', 'BUY', 1)")
    conn.commit()
    conn.close()
    migrate(path)
    backup = sqlite3.connect(path + ".v0.bak")
    assert backup.execute("SELECT COUNT(*) FROM trades").fetchone()[0] == 2
    backup.close()


def test_two_processes_can_start_on_an_old_database_together(tmp_path):
    """The API and the scheduler do, on every deploy."""
    path = str(tmp_path / "old.db")
    _database_from_march(path)
    code = "import sys; from live.database import Database; print(len(Database(sys.argv[1]).get_all_trades()))"
    started = [subprocess.Popen([sys.executable, "-c", code, path], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True) for _ in range(4)]
    for process in started:
        out, err = process.communicate(timeout=60)
        assert process.returncode == 0, err
        assert out.strip() == "1"


# ------------------------------------------------------------------- contention

def test_reading_is_not_blocked_by_an_unfinished_write(db):
    db.log_trade("Momentum", "AAPL", "BUY", 1)
    writer = connect(db.db_path)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO trades (timestamp, strategy, ticker, side, qty) VALUES ('t','Momentum','MSFT','BUY',1)")
    assert [t["ticker"] for t in db.get_all_trades()] == ["AAPL"], "sees the last committed state"
    writer.commit()
    writer.close()
    assert len(db.get_all_trades()) == 2


def test_writers_wait_for_each_other(db):
    """Forty writes from two processes and two threads, none lost and none refused."""
    code = textwrap.dedent("""
        import sys
        from live.database import Database
        db = Database(sys.argv[1])
        for i in range(10):
            db.log_execution("Momentum", sys.argv[2], "1", "NO_TRADE", "test")
    """)
    others = [subprocess.Popen([sys.executable, "-c", code, db.db_path, t]) for t in ("AAPL", "MSFT")]
    errors = []

    def write(ticker):
        try:
            for _ in range(10):
                db.log_execution("Momentum", ticker, "1", "NO_TRADE", "test")
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=write, args=(t,)) for t in ("NVDA", "XOM")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [p.wait(timeout=60) for p in others] == [0, 0]
    assert errors == []
    assert len(db.get_execution_logs(limit=1000)) == 40


def test_a_failed_write_leaves_nothing_behind_and_releases_the_lock(db):
    db.record_intent("id-1", "Momentum", "AAPL", "BUY", 5, 100.0)
    with pytest.raises(sqlite3.Error):
        db.confirm_intent("id-1", "order-1", object())  # a status sqlite cannot store
    assert db.get_all_trades() == []
    assert [p["client_order_id"] for p in db.pending_intents()] == ["id-1"]
    db.confirm_intent("id-1", "order-1", "accepted")
    assert len(db.get_all_trades()) == 1 and db.pending_intents() == []

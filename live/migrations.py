"""
The database schema, and how an existing database gets to it.

PRAGMA user_version holds the number of the last migration applied. Each one runs in a
transaction that takes the write lock first, so the API and the scheduler can start
together. Before changing a database that holds records, a copy is saved next to it.

Rules, so that an older deploy still works on a newer database (a rollback):
only add tables, columns, indexes and triggers; never drop, rename or rewrite.
"""

import os
import sqlite3
import time

BUSY_TIMEOUT_SECONDS = 30


def connect(path):
    """
    A connection that waits for a writer instead of failing.

    synchronous stays at FULL, the default: an order intent has to survive a power cut.
    """
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    return conn


def _add_columns(conn, table, *columns):
    existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for ddl in columns:
        if ddl.split()[0] not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _baseline(conn):
    """Everything that existed before versions were recorded. Safe on any of those."""
    conn.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, strategy TEXT NOT NULL,
        ticker TEXT NOT NULL, side TEXT NOT NULL, qty REAL NOT NULL, price REAL,
        order_id TEXT, status TEXT, params TEXT)""")
    _add_columns(
        conn, "trades", "params TEXT",
        # price is the decision-time close, not a fill: a DAY market order placed after
        # the close fills at the next open. filled_avg_price is the fill.
        "filled_qty REAL", "filled_avg_price REAL", "reconciled_at TEXT",
        # Alpaca rejects a repeated client_order_id, so a double-fired run cannot double up.
        "client_order_id TEXT",
        # "queued_next_open" or "immediate_intraday". The backtest can only reproduce the first.
        "fill_model TEXT",
        # Provenance, from live/broker_sync.py. NULL means "as the executor wrote it".
        "filled_at TEXT",
        "fill_source TEXT",      # 'broker_sync' when the fill came from the sync
        "price_source TEXT",     # 'decision_log' when price was recovered from execution_logs
        "record_source TEXT")    # 'restored' after a deletion, 'recovered' after a crash
    conn.execute("""CREATE TABLE IF NOT EXISTS portfolio_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, strategy TEXT NOT NULL,
        portfolio_value REAL NOT NULL, cash REAL NOT NULL, positions TEXT)""")
    # NULL means "written before this check existed", not "verified good".
    _add_columns(conn, "portfolio_snapshots", "data_quality TEXT")
    conn.execute("""CREATE TABLE IF NOT EXISTS execution_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL, strategy TEXT NOT NULL,
        ticker TEXT NOT NULL, signal TEXT, action TEXT NOT NULL, reason TEXT NOT NULL,
        details_json TEXT)""")
    # What Alpaca says happened. trades is what the application decided.
    conn.execute("""CREATE TABLE IF NOT EXISTS broker_orders (
        order_id TEXT PRIMARY KEY, client_order_id TEXT, symbol TEXT NOT NULL, side TEXT NOT NULL,
        qty REAL, filled_qty REAL, filled_avg_price REAL, status TEXT, created_at TEXT,
        filled_at TEXT, synced_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS broker_executions (
        activity_id TEXT PRIMARY KEY, order_id TEXT NOT NULL, symbol TEXT NOT NULL,
        side TEXT NOT NULL, qty REAL NOT NULL, price REAL NOT NULL, transaction_time TEXT NOT NULL,
        synced_at TEXT NOT NULL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS broker_cash_activities (
        activity_id TEXT PRIMARY KEY, activity_type TEXT NOT NULL, net_amount REAL NOT NULL,
        symbol TEXT, effective_at TEXT NOT NULL, description TEXT, synced_at TEXT NOT NULL)""")
    # Written before an order is submitted and settled after. See live/order_intents.py.
    conn.execute("""CREATE TABLE IF NOT EXISTS order_intents (
        client_order_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, strategy TEXT NOT NULL,
        ticker TEXT NOT NULL, side TEXT NOT NULL, qty REAL NOT NULL, price REAL, params TEXT,
        fill_model TEXT, state TEXT NOT NULL, order_id TEXT, error TEXT, updated_at TEXT NOT NULL)""")


def _run_records(conn):
    """A row for every session the scheduler ran, failed or missed; and its heartbeat."""
    conn.execute("""CREATE TABLE IF NOT EXISTS scheduler_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_date TEXT NOT NULL,   -- New York date
        trigger TEXT NOT NULL,        -- scheduled | catch_up | manual | none, for a missed run
        status TEXT NOT NULL,         -- running | completed | completed_with_problems |
                                      -- market_closed | failed | missed
        started_at TEXT NOT NULL,
        finished_at TEXT,
        problems TEXT NOT NULL DEFAULT '[]')""")
    # One row per name, replaced each time: what is true now, not history.
    conn.execute("""CREATE TABLE IF NOT EXISTS service_status (
        name TEXT PRIMARY KEY, updated_at TEXT NOT NULL, payload TEXT NOT NULL)""")


def _indexes(conn):
    # One trade per broker order, whatever the code above it does.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS trades_one_per_order ON trades(order_id) "
                 "WHERE order_id IS NOT NULL")
    for name, on in (
        ("trades_by_ticker", "trades(strategy, ticker, timestamp)"),
        ("snapshots_by_time", "portfolio_snapshots(timestamp)"),
        ("logs_by_time", "execution_logs(timestamp)"),
        ("runs_by_session", "scheduler_runs(session_date)"),
    ):
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {on}")


#: Tables holding history. Rows are added and, where noted below, completed.
RECORDS = ("trades", "portfolio_snapshots", "execution_logs", "broker_orders", "broker_executions",
           "broker_cash_activities", "order_intents", "scheduler_runs")


def _append_only(conn):
    """
    Refuse, in the database, to delete a record or overwrite a recorded value.

    Five deleted trade rows blocked META for months. A correction is
    a new, labelled row. Filling an empty field of a trade is allowed: that is how a fill
    price arrives.
    """
    for table in RECORDS:
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table} "
                     f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")
    for table in ("portfolio_snapshots", "execution_logs", "broker_executions", "broker_cash_activities"):
        conn.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table} "
                     f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")
    fixed = ("timestamp", "strategy", "ticker", "side", "qty", "price", "order_id",
             "filled_qty", "filled_avg_price", "filled_at", "record_source")
    changed = " OR ".join(f"(OLD.{c} IS NOT NULL AND NEW.{c} IS NOT OLD.{c})" for c in fixed)
    conn.execute("CREATE TRIGGER IF NOT EXISTS trades_keep_values BEFORE UPDATE ON trades "
                 f"WHEN {changed} BEGIN SELECT RAISE(ABORT, 'a recorded trade value cannot be changed'); END")


MIGRATIONS = (_baseline, _run_records, _indexes, _append_only)
LATEST = len(MIGRATIONS)


def _use_wal(conn):
    """
    Let readers and the writer work at the same time. Kept in the file, so it is done once.

    SQLite does not wait for this lock the way it does for others: it fails at once if
    another process has the file open. On a first deploy, the API and the scheduler do.
    """
    give_up = time.monotonic() + BUSY_TIMEOUT_SECONDS
    while True:
        try:
            if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal":
                return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
        if time.monotonic() > give_up:
            raise sqlite3.OperationalError("could not switch to WAL: the database stayed locked")
        time.sleep(0.05)


def version(conn):
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _has_records(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='trades'").fetchone()
                and conn.execute("SELECT 1 FROM trades UNION ALL SELECT 1 FROM portfolio_snapshots LIMIT 1").fetchone())


def _back_up(path, from_version):
    """
    Copy the database to <path>.v<N>.bak, replacing one left by an attempt that failed.

    The older version may have added records since that attempt. The caller holds the write
    lock and has checked the version, so this copy is always from before the migration.
    """
    target = f"{path}.v{from_version}.bak"
    partial = target + ".partial"
    source, copy = connect(path), sqlite3.connect(partial)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()
    os.replace(partial, target)
    return target


def migrate(path):
    """Bring the database at `path` to the latest schema. Returns the versions applied."""
    conn = connect(path)
    try:
        if version(conn) >= LATEST:
            return []
        _use_wal(conn)
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            at = version(conn)  # again, now that nobody else can be migrating
            if at < LATEST and _has_records(conn):
                _back_up(path, at)
            applied = []
            for number, step in enumerate(MIGRATIONS, start=1):
                if number > at:
                    step(conn)
                    applied.append(number)
            if applied:
                conn.execute(f"PRAGMA user_version = {LATEST}")
            conn.execute("COMMIT")
            return applied
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()

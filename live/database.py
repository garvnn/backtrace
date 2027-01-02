"""
The service's records: trades, snapshots, decisions, runs, and the scheduler's status.

Every timestamp column holds naive UTC. The schema, and the rules that keep these
records append-only, are in live/migrations.py.
"""

import json
from contextlib import contextmanager
from datetime import datetime, timezone

from live.migrations import connect, migrate


def utc_stamp():
    """
    Now, as the naive UTC ISO string every timestamp column holds.

    datetime.now() gave the same thing on Railway, whose clock is UTC, but local time
    on a laptop, and readers (parse_ts, the broker sync) treat these as UTC.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


def _loads(text, default=None):
    try:
        value = json.loads(text) if text else default
    except (TypeError, json.JSONDecodeError):
        return default
    return default if value is None else value


def _dumps(value):
    return None if value is None else json.dumps(value)


class Database:
    def __init__(self, db_path):
        self.db_path = db_path
        migrate(db_path)

    @contextmanager
    def _open(self, exclusive=False):
        """
        One transaction: committed on success, rolled back on error, always closed.

        exclusive takes the write lock at the start, for a read that decides a write.
        """
        conn = connect(self.db_path)
        try:
            with conn:
                if exclusive:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def _rows(self, sql, args=()):
        with self._open() as conn:
            return [dict(r) for r in conn.execute(sql, args)]

    # ------------------------------------------------------------ order intents

    def record_intent(self, client_order_id, strategy, ticker, side, qty, price=None,
                      params=None, fill_model=None):
        """
        Save the intent to place an order, before placing it.

        A second attempt under the same id on the same day reopens the row unless the
        broker already has the order, so a retry after a rejection is still recorded.
        Returns the state the id was in before, or None if it is new.
        """
        now = utc_stamp()
        with self._open(exclusive=True) as conn:
            previous = conn.execute("SELECT state FROM order_intents WHERE client_order_id=?",
                                    (client_order_id,)).fetchone()
            conn.execute(
                "INSERT INTO order_intents (client_order_id, created_at, strategy, ticker, side, "
                "qty, price, params, fill_model, state, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,'pending',?) "
                "ON CONFLICT(client_order_id) DO UPDATE SET state='pending', "
                "created_at=excluded.created_at, qty=excluded.qty, price=excluded.price, "
                "params=excluded.params, fill_model=excluded.fill_model, error=NULL, "
                "updated_at=excluded.updated_at "
                "WHERE order_intents.state != 'submitted'",
                (client_order_id, now, strategy, ticker, side, qty, price, _dumps(params), fill_model, now))
        return previous[0] if previous else None

    def close_intent(self, client_order_id, state, error=None):
        """Mark an intent as not having become an order."""
        with self._open() as conn:
            conn.execute("UPDATE order_intents SET state=?, error=?, updated_at=? "
                         "WHERE client_order_id=? AND state='pending'",
                         (state, error, utc_stamp(), client_order_id))

    def confirm_intent(self, client_order_id, order_id, status, qty=None, record_source=None):
        """
        The broker has the order: write its trades row and settle the intent, in one
        transaction. Safe to repeat; an order_id already in trades is not added twice.
        qty is the broker's, when known.
        """
        with self._open(exclusive=True) as conn:
            if not conn.execute("SELECT 1 FROM trades WHERE order_id=?", (order_id,)).fetchone():
                conn.execute(
                    "INSERT INTO trades (timestamp, strategy, ticker, side, qty, price, order_id, "
                    "status, params, client_order_id, fill_model, record_source) "
                    "SELECT created_at, strategy, ticker, side, COALESCE(?, qty), price, ?, ?, params, "
                    "client_order_id, fill_model, ? FROM order_intents WHERE client_order_id=?",
                    (qty, order_id, status, record_source, client_order_id))
            conn.execute("UPDATE order_intents SET state='submitted', order_id=?, updated_at=? "
                         "WHERE client_order_id=?", (order_id, utc_stamp(), client_order_id))

    def pending_intents(self):
        return self._rows("SELECT * FROM order_intents WHERE state='pending' ORDER BY created_at")

    # ------------------------------------------------------------------- trades

    def log_trade(self, strategy, ticker, side, qty, price=None, order_id=None, status="submitted",
                  params=None, client_order_id=None, fill_model=None):
        """
        Record a trade directly. The executor goes through confirm_intent() instead.

        price is the decision-time reference (the close), not a fill price.
        """
        with self._open() as conn:
            conn.execute(
                "INSERT INTO trades (timestamp, strategy, ticker, side, qty, price, order_id, status, "
                "params, client_order_id, fill_model) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (utc_stamp(), strategy, ticker, side, qty, price, order_id, status, _dumps(params),
                 client_order_id, fill_model))

    def get_all_trades(self, strategy=None):
        """Trades newest first. price is the decision price; filled_avg_price is the fill."""
        where, args = ("WHERE strategy = ?", (strategy,)) if strategy else ("", ())
        rows = self._rows(f"SELECT * FROM trades {where} ORDER BY timestamp DESC, id DESC", args)
        return [{**r, "params": _loads(r["params"])} for r in rows]

    def get_last_executed_signal(self, strategy, ticker):
        """1 if the latest trade recorded for (strategy, ticker) was a BUY, 0 a SELL, None if none."""
        rows = self._rows("SELECT side FROM trades WHERE strategy = ? AND ticker = ? "
                          "ORDER BY timestamp DESC LIMIT 1", (strategy, ticker))
        return {"BUY": 1, "SELL": 0}.get((rows[0]["side"] or "").upper()) if rows else None

    # ---------------------------------------------------------------- snapshots

    def log_portfolio_snapshot(self, strategy, portfolio_value, cash, positions, data_quality=None,
                               taken_at=None):
        """
        Record the account at the end of a run.

        taken_at is a utc_stamp() from before the account was read, so that an order
        filling during the read counts as coming after the snapshot.

        data_quality is the verdict of snapshot_health.reconcile_snapshot. A snapshot that
        failed it should not be written at all; this says which passing outcome it was.
        """
        with self._open() as conn:
            conn.execute(
                "INSERT INTO portfolio_snapshots (timestamp, strategy, portfolio_value, cash, "
                "positions, data_quality) VALUES (?,?,?,?,?,?)",
                (taken_at or utc_stamp(), strategy, portfolio_value, cash, json.dumps(positions),
                 data_quality))

    def get_portfolio_history(self, strategy=None):
        """Every snapshot, oldest first, defective ones included."""
        where, args = ("WHERE strategy = ?", (strategy,)) if strategy else ("", ())
        rows = self._rows(f"SELECT * FROM portfolio_snapshots {where} ORDER BY timestamp, id", args)
        return [{**r, "positions": _loads(r["positions"], {})} for r in rows]

    def get_first_snapshot_time(self):
        """When the record starts, or None."""
        return self._rows("SELECT MIN(timestamp) AS t FROM portfolio_snapshots")[0]["t"]

    def get_latest_snapshot(self):
        """The newest snapshot as {timestamp, positions}, or None."""
        rows = self._rows("SELECT timestamp, positions FROM portfolio_snapshots "
                          "ORDER BY timestamp DESC LIMIT 1")
        return {**rows[0], "positions": _loads(rows[0]["positions"], {})} if rows else None

    # ---------------------------------------------------------------- decisions

    def log_execution(self, strategy, ticker, signal, action, reason, details=None):
        """Record a decision, including a decision not to trade."""
        with self._open() as conn:
            conn.execute(
                "INSERT INTO execution_logs (timestamp, strategy, ticker, signal, action, reason, "
                "details_json) VALUES (?,?,?,?,?,?,?)",
                (utc_stamp(), strategy, ticker, signal, action, reason, _dumps(details)))

    def get_execution_logs(self, strategy=None, ticker=None, limit=200):
        """Decisions newest first."""
        clauses = [(c, v) for c, v in (("strategy = ?", strategy), ("ticker = ?", ticker)) if v]
        where = "WHERE " + " AND ".join(c for c, _ in clauses) if clauses else ""
        rows = self._rows(f"SELECT * FROM execution_logs {where} ORDER BY timestamp DESC, id DESC LIMIT ?",
                          (*[v for _, v in clauses], int(limit)))
        return [{**{k: v for k, v in r.items() if k != "details_json"},
                 "details": _loads(r["details_json"])} for r in rows]

    # ------------------------------------------------------------ broker mirror

    def broker_records(self):
        """(orders, activities) from the mirror, shaped like Alpaca's own JSON."""
        orders = [{**o, "id": o["order_id"]} for o in self._rows("SELECT * FROM broker_orders")]
        fills = [{**f, "id": f["activity_id"], "activity_type": "FILL"}
                 for f in self._rows("SELECT * FROM broker_executions")]
        cash = [{**c, "id": c["activity_id"], "created_at": c["effective_at"]}
                for c in self._rows("SELECT * FROM broker_cash_activities")]
        return orders, fills + cash

    # ----------------------------------------------------------- scheduler runs

    def start_run(self, session_date, trigger):
        with self._open() as conn:
            return conn.execute(
                "INSERT INTO scheduler_runs (session_date, trigger, status, started_at) "
                "VALUES (?,?,'running',?)", (str(session_date), trigger, utc_stamp())).lastrowid

    def finish_run(self, run_id, status, problems=()):
        with self._open() as conn:
            conn.execute("UPDATE scheduler_runs SET status=?, problems=?, finished_at=? WHERE id=?",
                         (status, json.dumps(list(problems)), utc_stamp(), run_id))

    def record_session(self, session_date, status, note=None):
        """A row for a session this scheduler did not run, written afterwards."""
        now = utc_stamp()
        with self._open() as conn:
            conn.execute("INSERT INTO scheduler_runs (session_date, trigger, status, started_at, "
                         "finished_at, problems) VALUES (?,'none',?,?,?,?)",
                         (str(session_date), status, now, now, json.dumps([note] if note else [])))

    def ran_between(self, start, end):
        """Were a decision and a snapshot both recorded between two times? A finished run leaves both."""
        span = [t.astimezone(timezone.utc).replace(tzinfo=None).isoformat() for t in (start, end)]
        return all(self._rows(f"SELECT 1 FROM {table} WHERE timestamp >= ? AND timestamp < ? LIMIT 1", span)
                   for table in ("execution_logs", "portfolio_snapshots"))

    def fail_interrupted_runs(self):
        """Runs still marked running when the scheduler starts died with the last process."""
        with self._open() as conn:
            return conn.execute(
                "UPDATE scheduler_runs SET status='failed', finished_at=?, problems=? WHERE status='running'",
                (utc_stamp(), json.dumps(["the scheduler stopped before this run finished"]))).rowcount

    def get_runs(self, limit=30):
        """Runs newest first."""
        rows = self._rows("SELECT * FROM scheduler_runs ORDER BY id DESC LIMIT ?", (int(limit),))
        return [{**r, "problems": _loads(r["problems"], [])} for r in rows]

    # ----------------------------------------------------------- current status

    def set_status(self, name, payload):
        with self._open() as conn:
            conn.execute("INSERT INTO service_status (name, updated_at, payload) VALUES (?,?,?) "
                         "ON CONFLICT(name) DO UPDATE SET updated_at=excluded.updated_at, "
                         "payload=excluded.payload", (name, utc_stamp(), json.dumps(payload)))

    def get_status(self, name):
        """{"updated_at", "payload"}, or None if it was never set."""
        rows = self._rows("SELECT updated_at, payload FROM service_status WHERE name=?", (name,))
        return {**rows[0], "payload": _loads(rows[0]["payload"], {})} if rows else None

"""
Rehearse a deployment on a copy of production, and the rollback after it.

    python -m scripts.rehearse_deploy [--deployed main] [--export DIR]

1. Build a database with the schema of the deployed commit, holding every trade,
   snapshot and decision log from an export.
2. Open it with this checkout's code, which migrates it, and run the broker sync
   against the exported broker records.
3. Check that every value production had recorded is still there, unchanged.
4. Open the migrated database with the deployed commit's code again, as a rollback
   would, and check that it still reads and writes.

Works on files in a temporary folder. No network, and production is never opened.
"""

import argparse
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

from scripts.reconcile_history import ROOT, latest_export, load_export


class ExportedBroker:
    """Answers the sync's two questions from an export."""

    def __init__(self, orders, activities):
        self.orders, self.activities = orders, activities


def deployed_database_class(ref, folder):
    source = subprocess.run(["git", "show", f"{ref}:live/database.py"], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout
    path = os.path.join(folder, "deployed_database.py")
    with open(path, "w") as f:
        f.write(source)
    spec = importlib.util.spec_from_file_location("deployed_database", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Database


def _insert(conn, table, rows, encode=()):
    columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    for row in rows:
        row = {k: (json.dumps(v) if k in encode and v is not None else v) for k, v in row.items()}
        keys = [c for c in columns if c in row]
        conn.execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                     [row[k] for k in keys])


def dump(path, tables):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    out = {t: [dict(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY id")] for t in tables}
    conn.close()
    return out


def changed_values(before, after):
    """
    Recorded (non-null) values that are missing or different afterwards, as
    (settled orders, everything else).

    An order that had no fill moving from the status it was submitted with to
    'filled' is the order completing, and is counted separately. Nothing else may change.

    Rows are matched by id, or by timestamp where the record has none (snapshots exported
    from a version of the API that left the id out).
    """
    settled, bad = 0, []
    for table, rows in before.items():
        key = "id" if rows and "id" in rows[0] else "timestamp"
        now = {r[key]: r for r in after[table]}
        for row in rows:
            for column, value in row.items():
                new = now.get(row[key], {}).get(column)
                if value is None or new == value:
                    continue
                if (table == "trades" and column == "status" and new == "filled"
                        and row.get("filled_avg_price") is None):
                    settled += 1
                else:
                    bad.append((table, row[key], column, value, new))
    return settled, bad


def rehearse(data, ref, folder, rollback=True):
    from live import broker_sync
    from live.account_check import check_account
    from live.database import Database
    path = os.path.join(folder, "production-copy.db")
    Deployed = deployed_database_class(ref, folder)
    Deployed(path)
    conn = sqlite3.connect(path)
    _insert(conn, "trades", data["railway_trades.json"], encode=("params",))
    _insert(conn, "portfolio_snapshots", data["railway_snapshots.json"], encode=("positions",))
    _insert(conn, "execution_logs",
            [{**r, "details_json": r["details"]} for r in data["railway_execution_logs.json"]],
            encode=("details_json",))
    conn.commit()
    conn.close()
    tables = ("trades", "portfolio_snapshots", "execution_logs")
    before = dump(path, tables)

    db = Database(path)
    broker_sync.fetch_orders = lambda client: client.orders
    broker_sync.fetch_activities = lambda client: client.activities
    broker = ExportedBroker(data["alpaca_orders.json"], data["alpaca_activities.json"])
    log = []
    broker_sync.sync(path, broker, log=log.append)
    again, _ = broker_sync.sync(path, broker, log=lambda m: None)
    after = dump(path, tables)

    settled, bad = changed_values(before, after)
    added = {t: len(after[t]) - len(before[t]) for t in tables}
    conn = sqlite3.connect(path)
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    unfilled = conn.execute("SELECT COUNT(*) FROM trades WHERE filled_avg_price IS NULL").fetchone()[0]
    conn.close()

    report, problems = check_account(db)

    rolled_back = None
    if rollback:  # the deployed code against the migrated file
        old = Deployed(path)
        old.log_trade("Momentum", "AAPL", "BUY", 1, price=1.0, order_id="rollback-check")
        rolled_back = (len(old.get_all_trades()) == len(after["trades"]) + 1
                       and len(old.get_portfolio_history()) == len(after["portfolio_snapshots"]))
    return {"rows": {t: len(r) for t, r in before.items()}, "added": added, "changed": bad, "settled": settled,
            "log": log, "second_sync": {k: len(v) for k, v in again.items() if v},
            "integrity": integrity, "trades_without_fill": unfilled, "rollback_works": rolled_back,
            "account": report, "account_problems": problems,
            "backup": os.path.exists(path + ".v0.bak")}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--deployed", default="main", help="commit production is running")
    p.add_argument("--export", default=latest_export())
    args = p.parse_args()
    if not args.export:
        sys.exit("No export found. Run: python -m scripts.reconcile_history export")
    manifest, data = load_export(args.export)
    with tempfile.TemporaryDirectory(prefix="rehearsal-") as folder:
        r = rehearse(data, args.deployed, folder)
    print(f"Production copy from the export of {manifest['fetched_at'][:16]}, schema of {args.deployed}")
    print(f"  rows before            {r['rows']}")
    print(f"  rows added by the sync {r['added']}")
    print(f"  orders settled         {r['settled']} (status as submitted -> filled)")
    for line in r["log"]:
        print(f"  sync: {line}")
    checks = {
        "no recorded value changed": not r["changed"],
        "nothing deleted": all(n >= 0 for n in r["added"].values()),
        "database integrity": r["integrity"] == "ok",
        "every trade has a fill price": r["trades_without_fill"] == 0,
        "second sync changes nothing": not r["second_sync"],
        "the account check finds no problem": not r["account_problems"],
        "a copy from before the migration was kept": r["backup"],
        "deployed code still works on the migrated file": r["rollback_works"],
    }
    for name, ok in checks.items():
        print(f"  [{'ok' if ok else 'FAIL'}] {name}")
    a = r["account"]
    print(f"  holdings explained on {a['days_matched']} of {a['days']} days (not {', '.join(a['mismatched_dates'])}); "
          f"cash difference ${a['cash_difference']:.2f}; {len(a['untracked'])} untracked orders, "
          f"{sum(1 for o in a['untracked'] if o['explanation'])} explained")
    for problem in r["account_problems"]:
        print("       account check:", problem)
    for bad in r["changed"][:20]:
        print("       changed:", bad)
    if r["second_sync"]:
        print("       second sync:", r["second_sync"])
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()

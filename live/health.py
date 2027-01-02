"""
Is the service working? Judged from its records, by whoever asks.

Everything here comes from the database, so the answer does not depend on the scheduler
being alive to give it. assess() is pure: the same records and the same clock give the
same answer.
"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from analytics.reconciliation import parse_ts

NEW_YORK = ZoneInfo("America/New_York")
RUN_AT = time(16, 30)
#: A run takes about ten seconds. Later than this, something is wrong.
RUN_GRACE = timedelta(minutes=30)
#: Three heartbeats missed.
HEARTBEAT_LIMIT = timedelta(minutes=15)

OK, WARNING, FAILING = "ok", "warning", "failing"
RUN_STATUS = {"completed": OK, "market_closed": OK, "completed_with_problems": WARNING,
              "failed": FAILING, "missed": FAILING}


def due_at(day):
    """When the run for a New York date starts."""
    return datetime.combine(day, RUN_AT, NEW_YORK)


def covers_session(run):
    """Was this run for its session's close? A manual one that morning was not."""
    return parse_ts(run["started_at"]) >= due_at(date.fromisoformat(run["session_date"]))


def last_due_session(now):
    """The latest weekday whose 16:30 run should have finished by now. Holidays count: a run
    on one is recorded as market_closed."""
    local = (now - RUN_GRACE).astimezone(NEW_YORK)
    day = local.date() if local.time() >= RUN_AT else local.date() - timedelta(days=1)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day


def _check(name, status, detail):
    return {"name": name, "status": status, "detail": detail}


def _age(now, stamp):
    return now - parse_ts(stamp)


def _plain(delta):
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"


def _scheduler(now, status):
    if not status:
        return _check("scheduler", FAILING, "The scheduler has never reported.")
    age = _age(now, status["updated_at"])
    return _check("scheduler", OK if age <= HEARTBEAT_LIMIT else FAILING, f"Last heard from {_plain(age)} ago.")


def _broker(now, status, account):
    report = (status or {}).get("payload", {})
    if report.get("account_error"):
        # One bad read is normal around the close. Three in a row are not.
        level = FAILING if report.get("failed_reads", 0) >= 3 else WARNING
        return _check("broker", level, f"The account could not be read: {report['account_error']}")
    if not account:
        return _check("broker", FAILING, "The account has never been read.")
    return _check("broker", OK, f"Account read {_plain(_age(now, account['updated_at']))} ago.")


def _last_run(now, runs, first_seen):
    due = last_due_session(now)
    found = [r for r in runs if r["session_date"] == due.isoformat() and covers_session(r)]
    if not found:
        if not first_seen or parse_ts(first_seen) > due_at(due):
            return _check("daily_run", OK, "No run has been due since this service started recording them.")
        return _check("daily_run", FAILING, f"No run was recorded for {due}.")
    run = max(found, key=lambda r: r["id"])
    if run["status"] == "running":
        stuck = _age(now, run["started_at"]) > RUN_GRACE
        return _check("daily_run", FAILING if stuck else OK, f"The run for {due} is still going.")
    text = {"completed": f"The run for {due} completed.",
            "market_closed": f"The market was closed on {due}.",
            "completed_with_problems": f"The run for {due} finished with problems.",
            "failed": f"The run for {due} failed.", "missed": f"The run for {due} did not happen."}[run["status"]]
    return _check("daily_run", RUN_STATUS[run["status"]], " ".join([text, *run["problems"]]))


def _orders(pending):
    if pending:
        names = ", ".join(p["client_order_id"] for p in pending)
        return _check("orders", WARNING, f"Outcome unknown, to be settled by the next run: {names}.")
    return _check("orders", OK, "Every order placed has a known outcome.")


def assess(now, *, scheduler, account, runs, pending_intents):
    """{"status", "checked_at", "checks"}. The status is the worst of the checks."""
    checks = [
        _scheduler(now, scheduler),
        _broker(now, scheduler, account),
        _last_run(now, runs, (scheduler or {}).get("payload", {}).get("first_seen")),
        _orders(pending_intents),
    ]
    worst = max(checks, key=lambda c: [OK, WARNING, FAILING].index(c["status"]))["status"]
    return {"status": worst, "checked_at": now.isoformat(timespec="seconds"), "checks": checks}


def current(db, now=None):
    return assess(now or datetime.now(timezone.utc), scheduler=db.get_status("scheduler"),
                  account=db.get_status("account"), runs=db.get_runs(), pending_intents=db.pending_intents())

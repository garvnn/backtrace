"""Each way the service can fail turns /health red or amber, and says which."""

from datetime import datetime, timedelta, timezone

import pytest

from live import health

UTC = timezone.utc
#: A Tuesday, 18:00 in New York: that day's 16:30 run is over.
NOW = datetime(2026, 12, 22, 23, 0, tzinfo=UTC)


def _stamp(when):
    return when.replace(tzinfo=None).isoformat()


def _run(status="completed", session="2026-12-22", hour=21, minute=30, problems=(), id=1):
    day = datetime.fromisoformat(session)
    return {"id": id, "session_date": session, "status": status, "problems": list(problems),
            "started_at": _stamp(datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC))}


def _assess(now=NOW, beat_age=2, error=None, failed_reads=0, runs=None, pending=(), account=True,
            first_seen="2026-12-01T00:00:00"):
    at = _stamp(now - timedelta(minutes=beat_age))
    report = health.assess(
        now,
        scheduler={"updated_at": at, "payload": {"first_seen": first_seen, "account_error": error,
                                                 "failed_reads": failed_reads}},
        account={"updated_at": at, "payload": {}} if account else None,
        runs=[_run()] if runs is None else runs, pending_intents=list(pending))
    return report["status"], {c["name"]: (c["status"], c["detail"]) for c in report["checks"]}


def test_a_working_service_is_ok():
    status, checks = _assess()
    assert status == "ok", checks
    assert set(checks) == {"scheduler", "broker", "daily_run", "orders"}


def test_a_dead_scheduler_is_failing():
    status, checks = _assess(beat_age=16)
    assert (status, checks["scheduler"][0]) == ("failing", "failing")


def test_a_scheduler_that_never_started_is_failing():
    report = health.assess(NOW, scheduler=None, account=None, runs=[], pending_intents=[])
    assert report["status"] == "failing"


@pytest.mark.parametrize("failed_reads, expected", [(1, "warning"), (2, "warning"), (3, "failing")])
def test_an_unreadable_account_escalates(failed_reads, expected):
    status, checks = _assess(error="503", failed_reads=failed_reads)
    assert (status, checks["broker"][0]) == (expected, expected)


@pytest.mark.parametrize("run_status, expected", [
    ("completed", "ok"), ("market_closed", "ok"), ("completed_with_problems", "warning"),
    ("failed", "failing"), ("missed", "failing")])
def test_the_last_run_decides(run_status, expected):
    status, checks = _assess(runs=[_run(run_status, problems=["META: no bars"])])
    assert (status, checks["daily_run"][0]) == (expected, expected)
    assert "META: no bars" in checks["daily_run"][1]


def test_a_run_that_left_no_record_is_failing():
    status, checks = _assess(runs=[_run(session="2026-12-21")])
    assert (status, checks["daily_run"][0]) == ("failing", "failing")
    assert "2026-12-22" in checks["daily_run"][1]


def test_a_manual_run_that_morning_does_not_stand_in_for_the_evening():
    status, _ = _assess(runs=[_run(hour=13)])
    assert status == "failing"


def test_a_rerun_after_a_failure_clears_it():
    status, _ = _assess(runs=[_run("completed", hour=22, id=2), _run("failed", id=1)])
    assert status == "ok"


def test_a_stuck_run_is_failing():
    assert _assess(runs=[_run("running")])[0] == "failing"
    assert _assess(now=datetime(2026, 12, 22, 22, 0, tzinfo=UTC), runs=[_run("running")])[0] == "ok"


def test_nothing_is_due_before_the_close_or_at_the_weekend():
    monday_noon = datetime(2026, 12, 21, 17, 0, tzinfo=UTC)
    sunday = datetime(2026, 12, 20, 17, 0, tzinfo=UTC)
    for now in (monday_noon, sunday):
        assert _assess(now=now, runs=[_run(session="2026-12-18")])[0] == "ok"


def test_the_first_evening_after_a_deploy_is_not_a_failure():
    assert _assess(runs=[], first_seen="2026-12-22T22:00:00")[0] == "ok"


def test_summer_and_winter_runs_are_both_due_at_half_past_four_in_new_york():
    from datetime import date
    assert health.due_at(date(2026, 7, 7)).astimezone(UTC).hour == 20
    assert health.due_at(date(2026, 12, 22)).astimezone(UTC).hour == 21


def test_an_order_with_an_unknown_outcome_is_a_warning():
    status, checks = _assess(pending=[{"client_order_id": "Momentum-AAPL-20261222-BUY"}])
    assert (status, checks["orders"][0]) == ("warning", "warning")
    assert "AAPL" in checks["orders"][1]

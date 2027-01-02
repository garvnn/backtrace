"""
Pytest configuration for BackTrace live invariant tests.
"""

import os
import tempfile

import pytest

# Both before any application import: live.api opens DB_PATH and live.executor loads
# live/.env when imported, and neither overrides a variable that is already set.
#
# A fresh database per run, unless one is named, so a run never sees the last one's rows.
if not os.environ.get("DB_PATH"):
    os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="backtrace-tests-"), "test.db")
# No test may reach the real account. Tests that need keys set fake ones themselves.
os.environ["ALPACA_API_KEY"] = os.environ["ALPACA_SECRET_KEY"] = ""

LIVE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "live")

from live.database import Database

PRODUCTION_DB = os.path.join(LIVE_DIR, "trading.db")

# Collect per-test outcomes for terminal summary
_invariant_results = []


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "invariant: portfolio/system invariant check",
    )


@pytest.fixture(scope="session")
def db_path():
    """
    Resolved path to the test database.

    Fails fast if DB_PATH is unset or points at production without override.
    Schema tests open this with sqlite3 directly rather than through Database,
    so they need the path, not a connection.
    """
    path = os.environ.get("DB_PATH")
    if not path:
        pytest.fail(
            "DB_PATH is not set. Export a non-production test database path, e.g.\n"
            "  export DB_PATH=/tmp/backtrace_invariant_test.db"
        )

    path = os.path.abspath(path)
    if path == os.path.abspath(PRODUCTION_DB) and os.environ.get("INVARIANT_ALLOW_PRODUCTION") != "1":
        pytest.fail(
            f"DB_PATH points to production database ({PRODUCTION_DB}). "
            "Set INVARIANT_ALLOW_PRODUCTION=1 to override."
        )

    # Applies the schema and its migrations. Without this, a test pointed at a
    # path that does not exist yet gets an empty file from sqlite3.connect and
    # the schema assertions fail on a database that was simply never created.
    Database(path)
    return path


@pytest.fixture(scope="session")
def db(db_path):
    """Database connected to DB_PATH (test DB written by executor)."""
    return Database(db_path)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when != "call":
        return
    if not item.name.startswith("test_"):
        return
    status = "pass" if report.passed else ("flag" if "FLAGGED" in str(report.longrepr or "") else "fail")
    _invariant_results.append(
        {
            "name": item.name,
            "status": status,
            "detail": str(report.longrepr) if report.failed else "",
        }
    )


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if not _invariant_results:
        return

    passed = sum(1 for r in _invariant_results if r["status"] == "pass")
    failed = sum(1 for r in _invariant_results if r["status"] == "fail")
    flagged = sum(1 for r in _invariant_results if r["status"] == "flag")

    terminalreporter.write_sep("=", "INVARIANT TEST SUMMARY")
    for r in _invariant_results:
        label = r["status"].upper()
        terminalreporter.write_line(f"  [{label}] {r['name']}")
    terminalreporter.write_line(
        f"\n  Total: {len(_invariant_results)} | Passed: {passed} | Failed: {failed} | Flagged: {flagged}"
    )
    terminalreporter.write_sep("=", "")

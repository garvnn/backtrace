"""
Runs before any application import: live.api opens DB_PATH and live.settings loads live/.env
when imported, and neither overrides a variable that is already set.
"""

import os
import tempfile

import pytest

# Never the real database, whatever the shell has set.
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="backtrace-tests-"), "test.db")
# No test may reach the real account. Tests that need keys set fake ones themselves.
os.environ["ALPACA_API_KEY"] = os.environ["ALPACA_SECRET_KEY"] = ""


@pytest.fixture
def db(tmp_path):
    """An empty database at the latest schema."""
    from live.database import Database
    return Database(str(tmp_path / "test.db"))

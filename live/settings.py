"""Where the service's settings come from: the environment, then live/.env."""

import os

from dotenv import load_dotenv

LIVE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(LIVE_DIR)
load_dotenv(os.path.join(LIVE_DIR, ".env"))

DB_PATH = os.getenv("DB_PATH") or os.path.join(LIVE_DIR, "trading.db")

#: The published divergence result, written by scripts/divergence_study.py.
DIVERGENCE_JSON = os.path.join(ROOT, "docs", "divergence.json")

#: Browsers may call the API from these origins. ALLOWED_ORIGINS overrides the list.
DEFAULT_ORIGINS = ("https://backtrace-alpha.vercel.app", "http://localhost:3000")


def allowed_origins():
    named = [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    return named or list(DEFAULT_ORIGINS)


def catch_up_enabled():
    """
    Run a missed session's job late, the same evening?

    Off unless CATCH_UP_MISSED_RUN=1, because it decides when orders are placed. A
    missed session is recorded and reported either way.
    """
    return os.getenv("CATCH_UP_MISSED_RUN", "").strip() == "1"


def alpaca_keys():
    """(key, secret) for the paper account. Only the scheduler's process needs them."""
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise ValueError(
            "Missing Alpaca keys. Put ALPACA_API_KEY and ALPACA_SECRET_KEY in live/.env "
            "(paper keys: https://app.alpaca.markets/paper/dashboard/apis).")
    return key, secret

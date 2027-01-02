"""
The public API. Read-only, and it reads only the database and one published file.

It places no orders, deletes nothing, starts no computation and holds no broker keys, so
there is nothing here to authenticate. Orders are placed by live/scheduler.py alone.
"""

import logging
import os
import uuid
from typing import Annotated

from fastapi import FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from live import health, views
from live import log as logs
from live.database import Database
from live.settings import DB_PATH, allowed_origins

log = logging.getLogger("live.api")
logs.configure()

app = FastAPI(title="BackTrace", description="Backtest against live paper trading. Read-only.")


@app.middleware("http")
async def hide_internal_errors(request: Request, call_next):
    """
    The caller gets a reference; the details go to the log.

    Registered first, so it is inside the CORS middleware. Without CORS headers a browser
    hides the error, and the dashboard would say the API cannot be reached.
    """
    try:
        return await call_next(request)
    except Exception as exc:
        reference = uuid.uuid4().hex[:8]
        log.error("Unhandled error", exc_info=exc, extra={"reference": reference, "path": request.url.path})
        return JSONResponse({"detail": "Internal error.", "reference": reference}, status_code=500)


app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(), allow_methods=["GET"],
                   allow_credentials=False)

db = Database(DB_PATH)

Ticker = Annotated[str | None, Query(pattern=r"^[A-Za-z]{1,7}([.][A-Za-z])?$")]
Limit = Annotated[int, Query(ge=1, le=1000)]


@app.middleware("http")
async def response_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "public, max-age=3600" if request.url.path == "/divergence" \
        and response.status_code == 200 else "no-store"
    return response


@app.get("/")
def root():
    return {"service": "BackTrace", "trading": "paper only", "docs": "/docs", "started_by": os.getenv("STARTED_BY")}


@app.get("/health")
def get_health(response: Response):
    """
    Is the service working? 503 if a check is failing, 200 otherwise.

    "warning" is a 200: something needs looking at, and the service is still doing its job.
    """
    report = health.current(db)
    if report["status"] == health.FAILING:
        response.status_code = 503
    return report


@app.get("/account")
def get_account():
    """The paper account as the scheduler last read it: value, cash, holdings."""
    return views.account(db)


@app.get("/divergence")
def get_divergence():
    """The published study: how far live drifted from its backtest, and why."""
    return views.divergence()


@app.get("/orders")
def get_orders(limit: Limit = 200):
    """Every order: what was decided, what the broker did, and where each part came from."""
    return views.orders(db, limit)


@app.get("/reconciliation")
def get_reconciliation():
    """Does the record explain the account? From the last daily check; null before the first."""
    return views.reconciliation(db)


@app.get("/runs")
def get_runs(limit: Limit = 30):
    """The scheduler's runs, including failed and missed ones."""
    return {"runs": views.runs(db, limit)}


@app.get("/execution-logs")
def get_execution_logs(ticker: Ticker = None, limit: Limit = 200):
    """What the strategy decided for each ticker in each run, and why."""
    return {"execution_logs": db.get_execution_logs(ticker=ticker.upper() if ticker else None, limit=limit)}


# The next two are the tables as stored. scripts/reconcile_history.py exports them, so that
# every published number can be traced to a record.

@app.get("/trades")
def get_trades():
    return {"trades": db.get_all_trades()}


@app.get("/portfolio-history")
def get_portfolio_history():
    return {"history": db.get_portfolio_history()}

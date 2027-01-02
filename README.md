# BackTrace

Compares backtested trading strategies against live paper trading execution to measure real-world performance differences.

## Overview

BackTrace runs the same strategy in two modes: **backtesting** on historical data (Yahoo) and **live paper trading** via Alpaca, then measures the gap between them. A dashboard and API support side-by-side comparison and automated daily execution across a ten-name universe.

The two vendors are deliberate. Backtesting on Yahoo and trading on Alpaca is what makes the vendor component of the backtest/live gap measurable at all — `analytics/divergence.py` pulls Alpaca bars specifically to quantify it against Yahoo's. The cost is a symbol-mapping layer (`data/symbols.py`), since the two disagree on how to spell a class share.

**Tech stack:** Python (backtest engine), FastAPI (API), SQLite (state), React + Recharts (dashboard), Alpaca API (paper trading), APScheduler (daily runs).

**Features:**
- Monte Carlo simulation on backtest equity curves
- Two contrasting strategies: single-name trend (Momentum) and pairs (Stat Arb)
- Automated daily execution at market close (4:30 PM ET)
- Backtest vs live performance comparison in one interface
- Execution decision logs (trade + no-trade reasons with diagnostics)

## Strategies Implemented

1. **Momentum** — 6-month lookback: long when 6-month return is positive, otherwise flat/cash. Runs live.
2. **Statistical Arbitrage** — Pairs trading on configured equity pairs (e.g. AAPL/MSFT, GOOGL/META) using spread mean reversion. Backtest only.

An earlier MA Crossover strategy was retired. It never traded live; historical rows that carry
its name (or its older key, `MeanReversion`) still resolve through `strategies/naming.py`.

## Results

Paper trading only, unattended on Railway since March 2026. Full write-up, method and limits:
[docs/divergence.md](docs/divergence.md).

| 2026-03-17 to 2026-12-31 | |
|---|---|
| Live paper account | **−0.49%** |
| Backtest, same start and same rules | **+1.65%** |
| Gap | **−213 bp**, 95% interval −862 to +431 |
| SPY, for context | +9.04% |

The gap is real but not statistically distinguishable from zero, and the strategy lost to SPY in both
forms. What the project shows is where the gap came from:

| Cause | bp |
|---|---:|
| Software defects (five, each traced and explained) | −154 |
| Fill prices versus the official open | −89 |
| Backtest's 10 bp cost assumption, which paper trading does not charge | +82 |
| Dividends the paper account did not pay | −46 |
| Price vendor (Alpaca versus Yahoo) | +1 |
| Unexplained | −8 |

The split is trusted because the simulation first had to reproduce the account: all 1,960 logged
signals and all 81 order decisions, 74 of them purely from the strategy's rules.

The largest single cause was one evening when the broker returned an empty position list and the
executor bought four stocks it already held. That and the other failures are in
[docs/incidents.md](docs/incidents.md).

### The record behind it

The database turned out not to be a complete record of the account. Replaying Alpaca's own executions,
dividends and fees reproduces the recorded holdings on 203 of 204 days and the final cash balance to
the cent. The one exception is the empty reading above. Ten filled orders were missing from the
database; each is accounted for in [docs/untracked-orders.md](docs/untracked-orders.md).

```bash
python -m scripts.reconcile_history export      # read-only copy of both records, hashed
python -m scripts.reconcile_history reconcile   # offline
python -m scripts.divergence_study fetch        # market prices, hashed
python -m scripts.divergence_study run          # offline, deterministic
```

## Known gaps

Tracked honestly rather than described as working.

- `GET /divergence-analysis` and the dashboard still compare a single-ticker backtest with the whole
  account, which is not a valid comparison. The result above does not use them.
- META entries are on a manual hold.
- Stat Arb's pair universe defaults to hand-picked sector groupings until `pairs_finder.py` is
  run. `GET /available-pairs/{ticker}` reports which universe is active, so this is visible
  rather than implied, but the tested set is not checked in.

Fixed gaps, and how each was diagnosed, are in the git history.

## What This Demonstrates

- **Validation of backtests:** Backtest results are theoretical; live execution reveals whether they hold under real orders and market conditions.
- **Transaction costs and timing:** Execution costs and fill timing can change realized returns relative to backtest assumptions.
- **Real-world constraints:** Slippage, liquidity, and order execution differ from idealized backtest assumptions; comparing backtest vs live quantifies that gap.

## Technical Implementation

- **Backend:** FastAPI, SQLite (positions and run history), Alpaca API for paper orders and market data.
- **Frontend:** React, Recharts for equity curves and comparison charts.
- **Automation:** APScheduler triggers a daily job at 4:30 PM ET (after US market close); the job runs Momentum on the top 10 SPY tickers, then places DAY market orders that queue to the next open. Stat Arb is backtest-only — the scheduler does not run it live.
- **Features:** Monte Carlo simulation (API endpoint), multi-ticker runs, backtest engine with configurable transaction costs.

## Project Structure

```
backtrace/
├── data/              # Data loading and caching
├── strategies/        # Trading strategy implementations
├── engine/            # Backtest engines: single ticker, and the whole account
├── analytics/         # Reconciliation, divergence attribution, performance metrics
├── trading/           # Trade decision and sizing, shared by backtest and live
├── live/              # Paper trading service: API, scheduler, executor, SQLite DB
├── scripts/           # One-off CLI tools (diagnostics, reconciliation, reset)
├── tests/             # pytest suite
└── frontend/          # React dashboard
```

## Setup

### Installation

```bash
git clone https://github.com/garvnn/backtrace.git
cd backtrace
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

For the dashboard, install frontend dependencies:

```bash
cd frontend && npm install && cd ..
```

### Running locally

1. **Backtest only (no live trading):**
   ```bash
   python -m scripts.long_history_backtest --ticker AAPL --start 2015-01-01
   ```
   Run Python entry points from the project root as modules (`python -m ...`) so the packages resolve.

2. **Live module (API + dashboard):**
   - Create `live/.env` with `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` (paper keys from [Alpaca](https://app.alpaca.markets/paper/dashboard/apis)).
   - Optional: `BACKTRACE_API_KEY` enables the write endpoints (`POST /run-executor`,
     `DELETE /trades/{id}`), which are otherwise disabled. Callers send it as `X-API-Key`.
     Leave it unset in a public deployment — a browser button cannot hold a secret, so the
     dashboard's "Run Strategy" button is deliberately inert there. The scheduler places the
     real trades on its own.
   - Optional: `ALLOWED_ORIGINS`, a comma-separated list of frontend origins. Defaults to `*`.
   - From project root:
     ```bash
     uvicorn live.api:app --reload
     ```
   - In another terminal, from project root:
     ```bash
     cd frontend && npm start
     ```
   - Open the dashboard (e.g. http://localhost:3000) and use the API (e.g. http://localhost:8000).

3. **Daily automated execution:**
   ```bash
   python -m live.scheduler
   ```
   Runs every weekday at 4:30 PM ET. To test without waiting, uncomment the optional test job in `live/scheduler.py` (runs once shortly after start), then comment it back out for production. Stop with **Ctrl+C**.

### Tests

```bash
pytest
```

Each run uses a temporary database and blank broker keys. The checks in `tests/test_invariants.py` need
recorded data: point `DB_PATH` at a copy of a real database. They refuse `live/trading.db` itself.

### Execution decision logs

The live executor records a decision log on every run, including no-trade outcomes.

- Table: `execution_logs` in the live SQLite DB
- API: `GET /execution-logs?strategy=Momentum&ticker=AAPL&limit=200`
- UI: Trades tab -> **Decision Logs**

Common `reason` values:

- `entry_buy_signal` / `exit_sell_signal`: a trade was executed
- `already_in_position` / `already_flat`: signal did not require a new order
- `order_pending`: an order for this is already waiting to fill
- `entry_held`: new entries in this ticker are on hold (`live/holds.py`)
- `position_read_inconsistent`: the broker's position list lost a holding; not traded
- `signal_unchanged`: historical rows only; the last recorded trade was on the same side
- `qty_zero`: computed order quantity was 0
- `insufficient_data`: executor skipped due to missing bars
- `hold_state` / `already_in_target_position`: pair strategy stayed in current state

### Deployment

Run the scheduler in the background with a process manager (e.g. systemd, screen, tmux) or a PaaS (e.g. Railway). Ensure the server timezone or cron is set for Eastern Time so the 4:30 PM ET run is correct. For the API and frontend, deploy FastAPI and the React build to your chosen host; keep `live/.env` and the SQLite DB path consistent.

**Railway (API + scheduler in one service):** Use a single service with a volume mounted at `/data` and `DB_PATH=/data/trading.db`. Start command (run from project root so uvicorn can import the app):

```bash
python -m live.scheduler & exec uvicorn live.api:app --host 0.0.0.0 --port $PORT
```

**Vercel (frontend):** In Project Settings → Environment Variables, set `REACT_APP_API_URL` to your deployed API URL (e.g. `https://your-api.up.railway.app`). Otherwise the app defaults to `http://localhost:8000`, so visitors get a browser "Access other apps" prompt and the portfolio shows $0 until they allow (and only works if your machine is running the API).

## Metrics Calculated

- **Total return:** (Final value − Initial capital) / Initial capital
- **Sharpe ratio:** Annualized risk-adjusted return
- **Max drawdown:** Largest peak-to-trough decline
- **Number of trades:** Total buy/sell executions

## Author

Garv Narang — quantitative finance and market microstructure exploration.

## License

Code: MIT — see [LICENSE](LICENSE).

**Market data is not covered by that license.** BackTrace downloads prices at runtime and the repository contains none:

- **Yahoo Finance** (via [yfinance](https://github.com/ranaroussi/yfinance), itself Apache-2.0) is an unofficial interface to Yahoo's public pages. Yahoo's terms permit personal use only; do not redistribute the data or use it commercially.
- **Alpaca** market data is subject to Alpaca's market-data terms, which also restrict redistribution.

If you fork this project, keep downloaded data out of version control (`results/` and `*.db` are gitignored for this reason) and do not serve raw price data from a public deployment.

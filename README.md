# BackTrace

Compares backtested trading strategies against live paper trading execution to measure real-world performance differences.

## Overview

BackTrace runs the same strategy in two modes: **backtesting** on historical data (Yahoo) and **live paper trading** via Alpaca, then measures the gap between them. A dashboard and API support side-by-side comparison, Monte Carlo robustness testing, and automated daily execution across a ten-name universe.

The two vendors are deliberate. Backtesting on Yahoo and trading on Alpaca is what makes the vendor component of the backtest/live gap measurable at all — `analytics/divergence.py` pulls Alpaca bars specifically to quantify it against Yahoo's. The cost is a symbol-mapping layer (`data/symbols.py`), since the two disagree on how to spell a class share.

**Tech stack:** Python (backtest engine), FastAPI (API), SQLite (state), React + Recharts (dashboard), Alpaca API (paper trading), APScheduler (daily runs).

**Features:**
- Monte Carlo simulation on backtest equity curves
- Multi-strategy and multi-ticker support
- Automated daily execution at market close (4:30 PM ET)
- Backtest vs live performance comparison in one interface
- Execution decision logs (trade + no-trade reasons with diagnostics)

## Strategies Implemented

1. **Momentum** — 6-month lookback: long when 6-month return is positive, otherwise flat/cash.
2. **MA Crossover** — 50/200-day moving average crossover: long when 50-day MA is above 200-day MA.
3. **Statistical Arbitrage** — Pairs trading on configured equity pairs (e.g. AAPL/MSFT, GOOGL/META) using spread mean reversion. Backtest only.

Only Momentum runs live. The other two are available to backtest.

Note on naming: the MA Crossover strategy is trend-following (long while the fast MA is above
the slow one), not mean-reverting. It previously lived in `mean_reversion.py` as
`MeanReversionStrategy`, which is why backtest rows saved before the rename are keyed
`MeanReversion`; `strategies/naming.py` maps the spellings in one place.

## Results

### The live track record

Paper trading has run unattended on Railway since March 2026. As of **2026-08-25**:

| | |
|---|---|
| Trading days | 118 (2026-03-17 → 2026-08-28, no gaps) |
| Account snapshots | 1,174 (1 excluded, see below) |
| Orders submitted | 45 |
| Universe | 10 largest SPY holdings |
| Strategy | Momentum (120-day lookback), long/flat |
| Live return | **+2.75%** (103,652.54 → 106,501.42) |
| Max drawdown | **−7.04%** (2026-05-14 → 2026-06-25) |

The return is measured from the **first snapshot**, not from the configured $100,000 starting
capital. Those differ — the account had already drifted before the first snapshot was written —
so measuring against the configured number credits the strategy with $3,652 of history that
predates the record. `/performance` and `/live-benchmark` now agree because both measure the
same window.

The drawdown figure is the one worth explaining. Measured over the raw snapshots it reads
−61.24%, and that number is an artifact of a single defective row on 2026-07-07: at 16:30 ET
Alpaca returned `portfolio_value == cash` with no positions, between two days holding six
positions worth ~$105k. Snapshots are now checked against the marked value of what is held
before being written (`live/snapshot_health.py`), and historical rows of that shape are excluded
from metrics rather than deleted: 1 row of 1,174. With it excluded the real figure is −7.04%,
which is what a long/flat momentum strategy on ten large-cap names actually did over six weeks.
Reproduce either with:

```bash
python -m scripts.diagnose_drawdown --url <your-api-url>
```

which prints both, names the excluded row, and does not delete it.

### The divergence figure

**Not yet reported.** The attribution machinery exists (`analytics/divergence.py`, with
confidence intervals from the block bootstrap in `analytics/robustness.py`), and the live equity
curve above is trustworthy — it is Alpaca's own account value, so it reflects whatever actually
filled. What is missing is *per-trade* attribution: all 45 orders were recorded at submission
and never polled again, so the trades table holds decision-time reference prices, not fills.
Reconciliation now runs at the start of each daily job, so trades from here forward carry a
terminal status and a real `filled_avg_price`; the 45 historical ones cannot be recovered.

The intended output, once enough reconciled trades accumulate:

```
Over N trading days, M reconciled trades, 10-name universe:
Momentum (120d) returned +A.A% live vs +B.B% backtested — a gap of −C.C% ± D.D%

Attribution:
  −x.x%   execution timing (T+1 open fills vs. same-bar close)
  −x.x%   transaction cost
  −x.x%   data vendor (Alpaca IEX vs. Yahoo consolidated closes)
  −x.x%   unexplained
```

No backtest number is quoted here yet, deliberately. The database holds 27 saved runs of
Momentum on AAPL over the same window reporting three different answers (+29.65% and +3.84%,
all at 49 trades) because the sizing code changed between them and nothing recorded which
version produced which row. Saved runs now carry a fingerprint of the code that produced them
and results from different code are no longer comparable; the number will be quoted once a run
under the current engine exists.

## Known gaps

Tracked honestly rather than described as working.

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
- **Automation:** APScheduler triggers a daily job at 4:30 PM ET (after US market close); the job runs Momentum on the top 10 SPY tickers, then places DAY market orders that queue to the next open. Stat Arb and MA Crossover are backtest-only — the scheduler does not run them live.
- **Features:** Monte Carlo simulation (API endpoint), multi-ticker and multi-strategy runs, backtest engine with configurable transaction costs.

## Project Structure

```
backtrace/
├── data/              # Data loading and caching
├── strategies/        # Trading strategy implementations
├── engine/            # Backtesting execution engine
├── analytics/         # Performance metrics (Sharpe, drawdown, Monte Carlo)
├── trading/           # Position sizing shared by backtest and live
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
   python -m scripts.long_history_backtest --ticker AAPL --strategy Momentum --start 2015-01-01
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
DB_PATH=/tmp/backtrace_test.db pytest
```

`DB_PATH` must point at a throwaway database; the suite refuses to run against `live/trading.db`.

### Execution decision logs

The live executor records a decision log on every run, including no-trade outcomes.

- Table: `execution_logs` in the live SQLite DB
- API: `GET /execution-logs?strategy=Momentum&ticker=AAPL&limit=200`
- UI: Trades tab -> **Decision Logs**

Common `reason` values:

- `entry_buy_signal` / `exit_sell_signal`: a trade was executed
- `already_in_position` / `already_flat`: signal did not require a new order
- `signal_unchanged`: same side was already executed previously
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

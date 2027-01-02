# BackTrace

[![CI](https://github.com/garvnn/backtrace/actions/workflows/ci.yml/badge.svg)](https://github.com/garvnn/backtrace/actions/workflows/ci.yml)

**How far does live paper trading drift from its backtest, and why?** BackTrace runs one strategy both ways,
over the same days and from the same starting account, then traces the gap to its causes.

Trading is on paper only, through Alpaca. No real money is involved anywhere in this project.

**[Live dashboard](https://backtrace-alpha.vercel.app)** · [Full write-up](docs/divergence.md) · [What went wrong](docs/incidents.md)

## Result

| March 17 to December 31, 2026 | |
|---|---|
| Live paper account | **−0.49%** |
| Backtest, same start and same rules | **+1.65%** |
| Gap | **−213 bp**, 95% interval −862 to +431 |
| SPY, for context | +9.04% |

Live did worse than its backtest, but nine months is too short to say that it would keep doing so: the
interval includes zero. The strategy lost to SPY either way. What the project shows is where the gap came
from:

| Cause | bp |
|---|---:|
| Software defects (five, each traced) | −154 |
| Fill prices versus the official open | −89 |
| The backtest's assumed 10 bp cost, which paper trading does not charge | +82 |
| Dividends the paper account did not pay | −46 |
| Price vendor, Alpaca versus Yahoo | +1 |
| Unexplained | −8 |

The largest single cause was one evening when the broker returned an empty list of holdings and the software
bought four stocks it already owned.

**Why believe the split?** Before attributing anything, the simulation has to reproduce what the account
did. It matches all 1,960 logged signals and all 81 order decisions, 74 of them from the strategy's rules
alone. Separately, replaying Alpaca's own fills, dividends and fees explains the recorded holdings on 203 of
204 days and the final cash to the cent. The one exception is that evening.

## How it works

```mermaid
flowchart LR
  A[Alpaca paper account] <-->|orders, fills| S[Scheduler<br>weekdays 16:30 New York]
  S --> D[(SQLite<br>append-only records)]
  D --> P[Read-only API] --> W[Dashboard]
  D -->|export| V[Divergence study<br>offline]
  A -->|export| V
  Y[Yahoo prices] --> V
  V -->|divergence.json| P
```

- **Strategy:** Momentum. Hold a stock if it is up over the last 120 sessions, otherwise hold cash. Ten large
  US stocks share one pot of cash.
- **Each weekday at 16:30** the scheduler copies the broker's records, decides, and places orders that fill at
  the next open.
- **The backtest and the live system share their code** for deciding (`trading/decision.py`) and for
  sizing (`trading/sizing.py`).
- **Records cannot be rewritten.** The database refuses deletes and overwrites. A value recovered later is
  labelled with its source.
- **Failures are visible.** Every session has a row, even if the run failed or never started. `/health` fails
  when the scheduler goes quiet, and a scheduled check emails the owner.

| Folder | |
|---|---|
| `live/` | Scheduler, executor, order recovery, broker sync, health, API |
| `engine/`, `strategies/`, `trading/` | Backtests, the signal, and the shared decision and sizing |
| `analytics/` | Reconciliation and attribution |
| `frontend/` | Dashboard |
| `scripts/` | Commands for an operator |
| `research/` | Statistical Arbitrage and other studies. Never traded |

## Run it

Needs Python 3.13 and Node 24.

```bash
git clone https://github.com/garvnn/backtrace.git && cd backtrace
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The tests need no keys and no network. To see the dashboard with the published study:

```bash
uvicorn live.api:app
```

```bash
cd frontend && npm ci && npm start
```

It opens on http://localhost:3000. A new database has no account or orders yet, and the health page says that
the scheduler has never run.

To trade on your own **paper** account, copy `live/.env.example` to `live/.env`, add your keys, and run
`python -m live.scheduler`. The other settings are explained in that file.

### Reproducing the study

```bash
python -m scripts.reconcile_history export      # copy both records, read-only
python -m scripts.reconcile_history reconcile   # do they agree?
python -m scripts.divergence_study fetch        # market prices
python -m scripts.divergence_study run          # the numbers above
```

`reconcile` and `run` are offline and work from the saved, hashed files. The inputs behind the published numbers are private,
because the data vendors forbid sharing them, so you can check the method and the code but not rerun those exact
numbers.

## API

Read-only. Nothing in it can trade, write or start a computation.

| | |
|---|---|
| `/health` | Is it working? Answers 503 if not, with the reason |
| `/divergence` | The published study |
| `/account` | The paper account, as last read by the scheduler |
| `/orders` `/trades` `/execution-logs` | Orders and decisions, including decisions not to trade |
| `/runs` `/reconciliation` `/portfolio-history` | Each run, whether the records agree, and every snapshot |

## Limits

- One strategy, one account, nine months. Paper fills are Alpaca's simulation, not a real market's.
- The ten stocks are large today, which flatters both returns. It affects both sides, so the gap less.
- META purchases are on hold by decision, so live differs from the backtest there on purpose.
- The split between causes is approximate because they interact. The total is exact.

## More

[Method and full results](docs/divergence.md) · [Incidents](docs/incidents.md) ·
[Orders missing from the database](docs/untracked-orders.md) · [Deployment and rollback](docs/deployment.md) ·
[Scope and what is left](docs/roadmap.md)

## License

Code: [MIT](LICENSE). **Market data is not covered by it**, and none is in this repository. Yahoo's terms (data
comes through [yfinance](https://github.com/ranaroussi/yfinance)) allow personal use only, and Alpaca's restrict
redistribution. If you fork this, keep downloaded data out of git and do not serve raw prices publicly.

Garv Narang

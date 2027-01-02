# Roadmap

**Thesis:** measure, explain and validate the gap between a backtest and live paper trading. Work is in
only if it helps answer one of these:

1. How closely did the backtest match paper trading?
2. What caused the difference?
3. How do we know the numbers are right?

## Status

| # | Work | State |
|---|---|---|
| 1 | Reconcile the account against the broker | Done |
| 1 | Daily broker sync and backfill | Built, not deployed |
| 1 | Executor state from the broker, lost-order recovery, position guard | Built, not deployed |
| 1 | Portfolio backtest and divergence attribution | Done, offline |
| 2 | CI, scheduler heartbeat and missed-run alert, migrations, WAL and indexes, split `api.py` | Next |
| 3 | Bound and validate compute endpoints, remove trade deletion, close CORS, hide internal errors | Next |
| 4 | Risk context for the gap | After 2 and 3 |
| 5 | Incident diagnosis: rules first, then a model if it beats them | After 4 |
| 6 | Three-page dashboard showing the portfolio result | After 2 and 3 |

## Where the goals pull against each other

| Conflict | Resolution |
|---|---|
| Fixing executor state would buy META on the next run, and META is on hold | The accidental block became an explicit hold |
| The earlier plan used August 12 as the clean window | Replaced by September 17, when the code began to prevent duplicates. August 12 was clean by luck |
| Trade deletion is a dashboard feature and destroys audit records | Remove both. Corrections become new, labelled rows |
| Trading keys should be isolated, but Alpaca keys cannot be read-only | Split the API and scheduler into two services. Needs a deployment change, so needs approval |
| Diagnosis should use real evidence, and account data should not go to a model provider | Redact before sending, and measure whether redaction hurts. Needs approval and a budget |
| Ten real incidents are too few to evaluate anything | Generate labelled ones by injecting faults into database copies, and hold out whole fault types |

## Risk analytics: what earns a place

Judged by whether it explains the gap or the account.

- **Yes:** exposure over time for both accounts, rolling volatility and tracking error, beta to SPY of
  each account and of the gap, risk contribution by ticker.
- **Maybe:** expected shortfall, with its interval. About 200 days leaves roughly ten tail
  observations at 95%.
- **No:** multi-factor models (ten tickers and nine months cannot support them), VaR as a headline, and
  scenario libraries.

## Not doing

Microservices, Kafka, Kubernetes, another database, more strategies, price prediction, and any model
in the path of an order.

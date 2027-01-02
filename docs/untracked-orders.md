# The 10 untracked orders

`python -m scripts.reconcile_history reconcile` finds 10 filled Alpaca orders between the first
Railway snapshot (2026-03-17 17:50 UTC) and today that have no row in Railway's `trades` table.
Without them, replaying the account matches 1 of 198 daily snapshots; with them, 197 of 198.
Investigated 2026-12-23 using only read-only sources:

- Alpaca orders: `created_at` is when an order was really submitted. `submitted_at` (~08:00 UTC)
  is only when Alpaca's paper venue released the queued DAY order.
- Railway `/execution-logs`: one decision row per ticker per executor run. Starts 2026-03-23.
- Railway `trades` ids: the table is `AUTOINCREMENT`, so an id is never reused. A gap means a row
  was committed and later deleted.
- Git history.

They fall into three groups.

## 1. Five strategy trades whose rows were deleted (Apr 24 – Apr 30)

| Created (UTC) | Order | Railway decision log at the same second |
|---|---|---|
| 04-24 20:30:10 | BUY 28 UNH | `UNH BUY entry_buy_signal` 20:30:10 |
| 04-28 20:30:00 | BUY 36 AAPL | `AAPL BUY entry_buy_signal` 20:30:01 |
| 04-28 20:30:07 | BUY 20 BRK.B | `BRK.B BUY entry_buy_signal` 20:30:07 |
| 04-29 20:30:07 | SELL 20 BRK.B | `BRK.B SELL exit_sell_signal` 20:30:07 |
| 04-30 20:30:05 | SELL 14 META | `META SELL exit_sell_signal` 20:30:05 |

**Origin: Railway's own scheduler. These are real strategy decisions.** Every order matches a
decision the deployed executor logged at the same second.

**The rows were written, then deleted.** Railway trade ids jump from 13 (04-24 META) to 19
(05-05 NVDA): exactly five missing, the same five orders. The rows existed while they were in use.
Each run logs `last_executed_signal`, which is read from the `trades` table. UNH reads `1` from
04-27 to 04-30 and BRK.B reads `0` on 04-30. On **05-01** all of them fall back to what they were
before rows 14–18 existed: UNH `None`, BRK.B `None`, AAPL `0`, and META `1`, which means its sell
row was gone too. So the deletion happened between 04-30 20:30 and 05-01 20:30 UTC.

**Mechanism: almost certainly the dashboard's per-row Delete button.** At the time, `App.js` had a
Delete button on every trade, calling `DELETE /trades/{id}`, and that endpoint had no
authentication until commit `62044e5` (2026-08-26). No script in the history deletes individual
trades. `reset_portfolio.py` deletes everything, which would not leave ids 1–13 behind. The
records cannot show who pressed it: the endpoint was public and kept no audit trail.

**Consequences found later.** META's missing sell row blocked its entries for months, and AAPL's and
UNH's missing buy rows disabled the check that would have stopped two of July 7's four duplicate
buys. See [incidents.md](incidents.md).

## 2. A duplicate NVDA buy on the first evening (Mar 17)

| Created (UTC) | Order | Railway |
|---|---|---|
| 03-17 20:30:07 | BUY 54 NVDA | **no row** |
| 03-17 22:01:02 | BUY 54 NVDA | trade id 1 |

Both filled at the 03-18 open, giving the 108 shares sold on 03-23.

**The duplicate is explained.** A DAY market order placed after the close does not fill until the
next open. So at 22:01 Alpaca still showed no NVDA position, and the executor saw "flat, buy
signal" and bought again. Nothing stopped it: deterministic `client_order_id`s, which Alpaca
rejects when repeated, only arrived in September. Every order before that has a random UUID. The
22:01 run lines up with snapshots at 21:59:47 and 22:01:02, which looks like the then-unauthenticated
dashboard "Run Strategy" button or a restart.

**The first order's origin is not established.** Its timing (20:30:07, NVDA third in a run that
started at 20:30) matches a scheduled run. But no Railway row was ever committed for it: id 1 is
the 22:01 order, and ids are never reused. Execution logs only start on 03-23. Railway was
redeployed that day (commit `82dc0ee` "db fixes", 13:46 ET), and the scheduler of that era did
`from executor import ...`, which only works when run from inside `live/`. So two explanations
fit: the trade write failed in the deployed process, or a second scheduler process ran (a laptop
or an overlapping deploy) and logged to a different database. The records cannot tell them apart.
An earlier Railway project had also deployed this repository, up to 2026-03-11. GitHub records all four of
its deployments as failed, so it is a possible second process, with nothing to show that it was one.

## 3. Four test orders placed by pytest (Aug 4 – Aug 10)

| Created (UTC) | Created (ET) | Order |
|---|---|---|
| 08-05 02:03:01 | 08-04 22:03 | BUY 1 AAPL |
| 08-05 02:03:18 | 08-04 22:03 | BUY 1 AAPL |
| 08-05 02:07:23 | 08-04 22:07 | BUY 1 AAPL |
| 08-10 23:06:09 | 08-10 19:06 | BUY 1 AAPL |

**Origin: `live/test_order.py`, collected by pytest.** That file placed a 1-share AAPL DAY market
order at import time. Its name matched pytest's `test_*.py` pattern, so every `pytest` run that
reached `live/` placed a real paper order. Commit `053d517` (2026-08-10 21:21 ET) fixed this and
says so in its message. The times fit: off-schedule, with no Railway decision logs (the deployed
executor logs every run), three runs in four minutes on the evening of 08-04, and one on 08-10 two
minutes before commit `bebe302`. The file no longer exists.

## What this means for the analysis

| Group | Strategy trade? | Belongs in the account replay | Belongs in strategy-vs-backtest divergence |
|---|---|---|---|
| 1. Deleted rows (5) | Yes | Yes | Yes: they are missing strategy decisions, and should be restored to `trades`, labelled as restored |
| 2. NVDA duplicate (1) | Executor defect | Yes | As an execution defect: the strategy meant 54 shares and the account got 108 |
| 3. pytest orders (4) | No | Yes | No: exclude from strategy P&L, but they still moved cash and AAPL shares |

From 2026-08-12 onward there are no untracked orders. That window is clean because nothing went
wrong, not because the code yet prevented it: the test file was guarded on 08-10, but the write
endpoints were only gated on 08-26, and deterministic order ids arrived in September. If a
window guaranteed by the code matters, start it at the first order with a deterministic id (2026-09-17, `Momentum-XOM-20260917-SELL`).

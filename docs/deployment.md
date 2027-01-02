# Deployment

One Railway service runs the scheduler and the API from `start.sh`, with its database on a volume at
`/data/trading.db`. Vercel builds the dashboard from `frontend/`. Both deploy whatever lands on `main`.

## Releasing this version

Production runs `e17fa4c`. This version is five branches, each built on the one before it:

| Order | Branch | What it adds | What changes in production |
|---|---|---|---|
| 1 | `phase1/broker-sync` (PR 4) | Daily sync with Alpaca, historical backfill | **Writes to the database** |
| 2 | `phase1/executor-state` | Broker-based decisions, position guard, order recovery | **Changes trading** |
| 3 | `phase2/portfolio-divergence` | Whole-account backtest and the divergence study | Nothing: runs offline |
| 4 | `phase3/operations` | Run records, health, read-only API, `start.sh`, CI | **Changes the database, API and start command** |
| 5 | `phase4/dashboard` | Three-page dashboard | Replaces the site |

**Release them together, as one merge.** Branch 4 removes routes the old dashboard calls, and each separate
merge would be another restart to verify. The last branch contains the other four, so merging it also
marks PR 4 as merged. Use a merge commit, not a squash, to keep the history.

The database upgrade has been rehearsed from `main` and from each branch in the table. If they are released
separately anyway, **never release branch 4 without 5**: the last branch also carries a package without which
the scheduler in branch 4 does not start.

### What changes about trading

Replaying 2,000 logged decisions, the new code differs on five: the four duplicate buys of July 7, and
one META buy in April that the hold now covers.

1. Decisions use what the broker says is held and on order. The `trades` table is no longer read.
2. A stock that should be held but is missing from the broker's list, with no sell to explain it, is not
   traded. The run is recorded as having problems.
3. META is held explicitly, in `live/holds.py`. Removing the hold buys META at the next run if its signal is
   still buy.
4. Each order is saved before it is sent, and looked up by its ID if the reply is unclear. It is never sent twice.
5. Cash already promised to queued buys is not spent again.
6. The API can no longer trigger a run.

A missed run is recorded and reported, and **not** made up later. Setting `CATCH_UP_MISSED_RUN=1` changes that:
the run then happens late the same evening. It is off because it changes when orders are placed.

### What is written to the database

- **When it starts:** a copy is saved as `/data/trading.db.v0.bak`, then tables, columns, indexes and
  triggers are added. Nothing is dropped or rewritten.
- **At the first 16:30 run:** all broker orders, fills, dividends and fees are copied in. In `trades`, 44
  empty fill prices are filled and four deleted rows are restored, each labelled with its source. The
  deleted META sell is reported but not restored, because a rollback would bring back code that reads the
  last row and buys.

From then on the database itself refuses to delete a record or overwrite a recorded value.

### Steps

Times are New York. Merge while the market is closed, and **not within an hour of 16:30**: the service keeps
its own list of runs only from its first start, so a run skipped during that first start would not be reported.

1. Save the current records, and rehearse the upgrade on a copy of them:
   ```bash
   python -m scripts.reconcile_history export
   ```
   ```bash
   python -m scripts.rehearse_deploy --deployed origin/main
   ```
2. Push the branches and open the pull request. Wait for CI and the Vercel preview. The preview will report
   that it cannot load data, because it is calling the old API.
3. Merge. Railway and Vercel both deploy. No order is placed before the next 16:30 run.
4. Check it, read-only:
   ```bash
   python -m scripts.verify_production
   ```
5. After the next 16:30 run, run the same check again. Then look at **Execution & data**: the run should be
   listed as completed, and the records should explain every day but July 7.

Nothing needs changing in Railway. `railway.json` replaces the start command set in its dashboard; **leave
that setting in place**, because a rollback uses it. `BACKTRACE_API_KEY` is no longer read and can be removed.

### Rolling back

Roll back if step 4 or 5 fails and the cause is not obvious, or if a run places an order you cannot explain.

1. In Railway, open the service's deployments and redeploy the previous one. In Vercel, promote the
   previous deployment. To make it permanent, revert the merge on `main`.
2. **Leave the database alone.** The old code works on the upgraded file, which has been rehearsed. Its
   delete button will fail, because the database now refuses.
3. Treat it as temporary: the old code has no protection against another July 7.

`trading.db.v0.bak` is for a damaged file only. Restoring it loses every snapshot and decision since the
upgrade. Fills, dividends and fees can be fetched from Alpaca again.

## Running it

| Question | Where to look |
|---|---|
| Is it working? | `/health`, or **Execution & data**. Answers 503 when it is not |
| Who notices if nobody looks? | `monitor.yml` reads `/health` twice each weekday; a failure emails the repository owner. GitHub turns scheduled workflows off after 60 days without activity in the repository |
| What did a run do? | `/runs`, `/execution-logs`, and the JSON lines in Railway's log |
| A holding left without a sell (transfer, split) | The guard stops trading that stock and says so. Check the account, then `python -m scripts.accept_positions`. To explain the change to the daily account check, add it to `live/known_orders.py` |
| Do the keys and prices work? | `python -m scripts.check_alpaca` |
| Run by hand | `python -m live.scheduler --once`. **Places paper orders.** Refuses while the market is open |

The API process is started without the broker keys and does not use them. It still shares a container with
the scheduler, so this limits mistakes, not someone who already controls the container.

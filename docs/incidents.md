# What went wrong, why, and what prevents it now

The fixes described here are in this version of the code. Those for incidents 1 to 4, 9 and 10 first
reach production with the release in [deployment.md](deployment.md).

## 1. Four holdings bought twice (2026-07-07)

**What happened.** At 16:30 ET Alpaca returned an empty position list and a portfolio value equal to
cash, for the whole run. The account held six positions. The executor read that as flat and bought
AAPL, GOOGL, UNH and XOM again, for $39,644.

**How it surfaced.** At first only as a snapshot showing a 61% drawdown. That was diagnosed in August
as a data-quality problem and excluded from metrics. That the executor had *traded* on the same read
was found in January 2027, when a simulation of the account could not explain four orders.

**Why the existing check did not stop it.** The executor also skipped a buy if the last recorded trade
was a buy. That protected NVDA and BRK.B. It did not protect AAPL and UNH, because their buy rows had
been deleted by May 1 (incident 2), or GOOGL and XOM, which were bought
before the record starts.

**Consequence.** About −104 bp, and cash of −$10,218 by August 5. The code comments blamed margin
sizing for the negative cash. In simulation, cash never goes negative without the rebuys, even with
margin sizing; with the rebuys it dips below zero even when buys are limited to cash.

**Fix.** `live/position_guard.py` works out what should be held, from the last snapshot
and the orders filled since, and refuses a read that is missing any of it. The account endpoint agreed
with the empty list, so only continuity can catch this. Replayed over 2,000 real decisions it stops
that evening's reads and nothing else. Tests: `tests/test_order_safety.py`.

**The first version of this fix had a hole.** It compared with the last snapshot only, so a position
opened that same morning was not protected, which the code in production does protect. Independent
review found it before it was deployed.

## 2. META not traded for months (from 2026-05-01)

**What happened.** Five trade rows were deleted between the runs of April 30 and May 1 ([details](untracked-orders.md)). With
META's sell row gone, its last recorded signal stayed "buy", so the executor skipped 83 buy signals
as unchanged while the account held none.

**Root cause.** A bookkeeping table was an input to trading, and an unauthenticated endpoint could
delete from it. The endpoint is the likely cause; the records do not prove it.

**Fix.** The decision uses what the broker says is held and on order
(`trading/decision.py`). The trades table is written and never read to decide. Because that alone
would buy META on the next run, META is on an explicit hold in `live/holds.py`.

The delete endpoint is gone, and the database refuses deletes from any code.

**Still open.** The hold itself, which is a decision to make and not a defect.

## 3. One order submitted twice (2026-03-17)

A second run the same evening saw no NVDA position, because the first order was still waiting for the
open, and bought again. Where the first order came from is not established. Deterministic order IDs
(September) make the broker reject a repeat. The executor now also checks for open orders.

## 4. Orders that could be lost (found by review, not known to have happened)

If Alpaca accepted an order and the reply timed out, the retry was rejected as a duplicate and the
order was treated as failed and never recorded. A crash between submitting and saving did the same.

**Fix.** `live/order_intents.py` saves the intent first, looks the order up by its ID
after every error, and settles anything left over at the next run. It never resubmits. An order whose
outcome is unknown keeps its share of the run's cash budget, so the next ticker cannot spend it.

## 5. Real orders placed by the test suite (August 2026)

A file matching pytest's name pattern bought one share when imported. It is gone. Tests now run with
blank broker keys, so they cannot reach the account.

## 6. Buys sized off margin (until 2026-08-10)

Fixed in August: buys are limited by cash, through one sizing module shared with the backtest.

## 7. Signals computed on three price series (2026-03 to 2026-08)

Undocumented until the signals were recomputed. See [divergence.md](divergence.md). Any change of
price source now shows up as a mismatch in `signal_check`.

## 8. Checks that could not fail

- Two schema tests returned their result instead of asserting it, and two others swallowed every
  exception. Returning from a test is now an error.
- The snapshot check judged each row against its neighbour, so it caught only the first of July 7's
  ten bad rows.
- The backtest fingerprint did not cover sizing after that code moved to its own file.
- An empty download from Yahoo was cached permanently for its date range.

## 9. A session with no run (2026-06-11)

Production has no decision and no snapshot for June 11, an ordinary Thursday. It is the only session in the
record like that. Nobody noticed until January 2027, when a review asked why the study compared 199 of 201
sessions.

**Consequence.** None. Recomputed, all ten signals that day were the same as the day before and the day after,
so no order was due.

**Cause.** Not established: nothing recorded that a run had not happened.

**Fix.** Every weekday now gets a row in `scheduler_runs`, as completed, failed, missed or a holiday, and a missed
one fails `/health`, which emails the owner.

## 10. Failures nobody would have seen (found by review, not known to have happened)

- The scheduler ran in the background behind the API. If it crashed, the site stayed up and trading
  stopped. `start.sh` now restarts it, it reports every five minutes, and `/health` fails after fifteen
  without a report.
- Calls to the broker had no time limit. One that was never answered would have blocked every later run.
  They now give up after 30 seconds and are retried.
- The first version of the new account check reported a problem on every evening that placed an order, about
  one in three. An alarm like that gets ignored. It was caught before release.
- The old dashboard showed a failed request as $0. It now says that the request failed.
- Pinning the dependencies dropped `pytz`, which the Alpaca library needs and does not declare. The
  development tools install it too, so every local check passed. In production the site would have started and
  the scheduler would not. CI now loads every production module with only production's packages.
- On the first start after an upgrade, the scheduler and the API open the database together, and the one
  that lost the race failed with "database is locked". A test found this before release. It now waits.

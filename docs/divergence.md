# How far live paper trading drifted from its backtest, and why

Paper trading only. No real money is involved anywhere in this project.

Every number here is printed by `python -m scripts.divergence_study run` and stored in
[divergence.json](divergence.json). The run is offline and deterministic, from hashed exports of the
Alpaca account, the production database and market prices. Those exports are private because the
vendors' terms forbid redistribution, so a reader can check the method and the code but not rerun
the exact inputs.

## Result

| | Full record | Since order IDs became deterministic |
|---|---|---|
| Period (2026) | Mar 17 – Dec 31 | Sep 17 – Dec 31 |
| Sessions compared | 199 | 74 |
| Live paper account | **−0.49%** | **−3.16%** |
| Backtest, same start and rules | **+1.65%** | **−2.18%** |
| Gap | **−213 bp** (−$2,210) | **−98 bp** (−$1,041) |
| 95% interval for the gap | −862 to +431 bp | −391 to +140 bp |
| Tracking error, annualised | 4.42% | 3.21% |
| Correlation of daily returns | 0.902 | 0.968 |
| SPY, for context | +9.04% | −4.59% |

**Neither interval excludes zero.** Live did worse than the backtest, and the causes below are known,
but this record is too short to say that it would keep doing worse.

The strategy itself is not the achievement. Over the full record both versions lost to holding SPY
by more than seven points.

## Where the gap came from

In basis points of starting capital. Negative means it made live worse than the backtest.

| Cause | Full | Since Sep 17 | Kind |
|---|---:|---:|---|
| Empty position read on July 7: four holdings bought twice | −104 | – | Defect |
| Fill prices versus the official open | −89 | −66 | Market |
| Backtest charges 10 bp per trade; paper charges only fees | +82 | +27 | Assumption |
| Dividends the paper account did not pay | −46 | −4 | Simulator |
| Buys sized off margin, not cash, before August 10 | −38 | – | Defect |
| NVDA order submitted twice on March 17 | −26 | – | Defect |
| Deleted trade row: META entries blocked | +9 | −55 | Defect |
| Orders placed by the test suite | +5 | – | Defect |
| Decisions made on Alpaca prices, not Yahoo | +1 | +8 | Data |
| **Unexplained:** holdings the simulation did not reproduce | 0 | 0 | Remainder |
| **Unexplained:** live valued at 16:30, backtest at the close | −8 | −7 | Remainder |
| **Total** | **−213** | **−98** | |

Three things stand out.

**Software defects cost more than the market did.** The five defects add up to −154 bp of the −213.

**The 10 bp cost assumption was about right, for a different reason.** Paper trading charges almost
nothing, but its fills averaged 10.1 bp worse than the official open (84 fills, 95% interval −1.6 to
+22.8, median 2.5 minutes after the open). The two nearly cancel over the full record. Since
September fills have averaged 26.2 bp worse (29 fills, +2.6 to +52.1), so they no longer do.

**The data vendor barely mattered.** It was expected to be a main cause, and over the full record it is the smallest.

## What is left unexplained

Two things are reported as unexplained, and neither is growing.

**Holdings the simulation did not reproduce: 0 bp at the end, never more than 2 on any day.**

**Time of day: −8 bp.** Live is valued at 16:30 and the backtest at the official close, and prices move in
between. Over 198 days this averages −0.9 bp with a standard deviation of 8.9. One day's figure says
almost nothing about the next (correlation 0.08). The largest, +54 bp on October 28, was +7 the next day.
So −8 is where the last evening happened to land, and not a cost that builds up.

It could be removed by valuing both sides at the same moment, but there is no recorded 16:30 price for the
backtest to use. The figures come from `paths.parts_bp` in [divergence.json](divergence.json).

## Observed, reconstructed and simulated

| Kind | What | Source |
|---|---|---|
| Observed | Live account value, fills, fees, dividends | Production snapshots and Alpaca |
| Reconstructed | Five deleted trades, reference prices missing from the record | Broker orders and the decision log, labelled as such |
| Simulated | The backtest, and every cause in the table above | `engine/portfolio_backtest.py`, rerun with one cause switched at a time |
| Estimated | The intervals | Bootstrap of the daily differences |

So the amount given for a cause is always simulated: how the result changes when that cause is switched
off. The total is the measured account minus one simulated account.

## Why the explanation can be trusted

Before attributing anything, the simulation has to reproduce what the account did.

- **Signals: 1,960 of 1,960.** Recomputing every signal on the prices live was served matches
  production's decision log on every session.
- **Orders: 81 of 81** by date, ticker, side and share count, over 84 broker orders. 74 come purely
  from the strategy's rules. The other seven include shares copied from the record: the July 7
  rebuys, the second NVDA order and the test orders. Since September 17 it is 29 of 29 with nothing
  copied.
- **Every cause is needed.** Leaving any one out of the full-record simulation breaks the order match.
- **The remainder can be non-zero.** A planted mismatch is detected in
  `tests/test_portfolio_divergence.py`.

Getting to 1,960 exposed something undocumented: live computed its signals on three different price
series. They were unadjusted until May 5, dividend-adjusted SIP until August 28, and adjusted IEX
since. Assuming adjusted prices throughout leaves two signals and several orders unexplained.

## Method

**Same account.** Both sides start from the same recorded snapshot of cash and holdings, trade the
same ten tickers from shared cash in the same order, and use the same code to decide
(`trading/decision.py`) and to size (`trading/sizing.py`). The backtest decides on the close and fills
at the next official open. Share counts are whole. Prices are unadjusted, with dividends paid in cash.

**Attribution.** The causes interact. Shares bought twice use up cash that later buys needed, so
switching causes on in a fixed order would credit that interaction arbitrarily. Each figure is a
Shapley value: the average effect over every possible order, from 512 simulations
for the full record (32 for the later window, where fewer causes apply). The parts add up
exactly. `order_range_bp` in the JSON shows how far each figure moves with the order. Over the full
record that range is wide (fill prices: −282 to +30), so **treat the split as approximate and the total
as exact.** Since September the ranges are narrow (fill prices: −71 to −60).

**Intervals.** A circular block bootstrap of daily differences, in 10-day blocks with 10,000 draws.
Blocks of 5 and 20 days give similar results. On simulated data of the same length these "95%"
intervals covered the truth about 90–93% of the time for the full record and 87–89% for the shorter
one, so read them as slightly too narrow. For a one-off such as July 7 the amount is a fact about
what happened, and an interval around it says nothing about whether it will recur.

## Limits

- One strategy, one account, one nine-month period.
- Paper fills are Alpaca's simulation. The slippage here is the simulator's, not the market's.
- The ten tickers are large today. Choosing them is survivorship bias in the backtest's favour. It
  affects both sides equally, so it distorts the returns more than the gap.
- Two of 201 sessions have no live reading and are left out: July 7, when the broker's answer was wrong, and
  June 11, when nothing ran.
- Fixing the defects does not make the backtest right; it makes the next gap easier to read.

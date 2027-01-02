# Scope and completion

BackTrace measures, explains and validates the gap between a backtest and live paper trading. It is
finished when it answers three questions and keeps answering them unattended:

1. How closely did the backtest match paper trading?
2. What caused the difference?
3. How do we know the numbers are right?

## Acceptance criteria

| # | Done means | State |
|---|---|---|
| 1 | The comparison is account against account: same start, cash, tickers, sizing and timing | Met |
| 2 | The simulation reproduces every logged signal and order before anything is attributed | Met: 1,960 of 1,960 and 81 of 81 |
| 3 | The gap has an interval, and the unexplained part is reported, not forced to zero | Met: −213 bp, −862 to +431, 8 bp unexplained |
| 4 | Every recorded value is kept, and every supplied one is labelled | Met, and enforced by the database |
| 5 | Each known failure is prevented or reported, and has a test | Met |
| 6 | A stopped scheduler, failed run or missed run is visible without reading logs | Met locally |
| 7 | The public API cannot write, trade or start heavy work, and holds no keys | Met locally |
| 8 | The dashboard answers the three questions and never shows a failed request as a number | Met locally |
| 9 | CI passes on GitHub | Not yet run |
| 10 | Production runs this version, and passes `verify_production` after a real 16:30 run | Needs approval |
| 11 | Five sessions in a row with no unexplained order or holding | After 10 |

## Blockers

1. **Approval to release.** See [deployment.md](deployment.md). Until then production has no protection against
   another July 7.
2. **META.** Held by decision. Every session it stays held, live differs from the backtest for a reason that
   is a choice and not an error. Since September 17 that is −55 bp.

## Known limits, accepted

- The API and scheduler share a container, so broker keys are kept from the API process but not isolated.
- The study is run by hand and published as a file, because its inputs cannot be redistributed. The
  dashboard states the dates it covers.
- One strategy, one account, nine months. More time is the only thing that narrows the interval.

## Not planned

Risk analytics beyond volatility, drawdown and tracking error; more strategies; price prediction; any
model in the path of an order; microservices; another database. Statistical Arbitrage stays in
[research/](../research/README.md) and has never traded.

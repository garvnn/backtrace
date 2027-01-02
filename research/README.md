# Research

Kept apart from the live system. Nothing here has placed an order, and nothing in `live/` imports it.

```bash
python -m research.backtest AAPL --start 2000-01-01
python -m research.backtest KO PEP --start 2015-01-01 --monte-carlo
```

- `backtest.py`: one rule on one stock, or a pair, with $100,000 to itself. This is a study of the
  rule. It cannot be compared with the live account, which shares cash between ten tickers.
- `stat_arb.py`, `pair_backtest.py`, `pairs_finder.py`: Statistical Arbitrage, trading the spread between
  two stocks.
- `monte_carlo.py`: resamples a backtest's daily returns in blocks, with a fixed seed. It shows how much the
  result depends on the order those days came in. It is not a forecast.

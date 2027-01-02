"""Shared trading parameters so backtest and live execution stay aligned."""

INITIAL_CAPITAL = 100_000
MAX_DOLLAR_PER_STOCK = 10_000

# Share of available capital that may be deployed, holding the rest back.
#
# Named BUYING_POWER_FRACTION until the executor read it as licence to size against
# account.buying_power, which on a margin paper account is well above equity, while
# the backtest applied the same fraction to cash. That let production cash fall to
# -$10,218.35 in August 2026 (see trading/sizing.py).
# Capital is cash or equity. buying_power is a margin allowance, not money.
CAPITAL_FRACTION = 0.95

DEFAULT_COMMISSION = 0.001

# Alpaca market-data feed. The free plan serves IEX, a few percent of consolidated volume.
# Named here because Alpaca changed what it serves by default in August 2026, which moved the
# prices decisions are made on. Set ALPACA_DATA_FEED=sip with a paid subscription.
ALPACA_DATA_FEED = "iex"

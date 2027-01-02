"""
Tickers in which a person has decided the executor may not open a position.

A hold is a trading decision, so it is written down here, reviewed in a diff, and
logged by the executor as "entry_held" each time it applies. It never blocks an exit.

META: until the executor's state came from the broker, META was blocked by accident
(its deleted 2026-04-30 sell row left the last recorded signal at BUY). Fixing that
bug would have made the next run buy META. The decision on 2027-01-01 was to hold,
so the block is now explicit instead. Delete the entry to release it.
"""

ENTRY_HOLDS = {
    "META": "No new purchases, by decision on 2027-01-01. See docs/untracked-orders.md",
}


def entry_hold(ticker):
    return ENTRY_HOLDS.get(str(ticker).upper())

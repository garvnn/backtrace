"""
Record the account as it is, after a holding left it without a sell.

    python -m scripts.accept_positions            # show what is missing
    python -m scripts.accept_positions --confirm  # record a snapshot without it

The position guard (live/position_guard.py) refuses to trade a ticker, or to record a
snapshot, when a holding vanishes unexplained. A merger or a ticker change does that for
good reason. Check the account at Alpaca first: on 2026-07-07 the holdings were there,
and only the broker's reply was wrong.

Places no orders. Run it where the service's database is.
"""

import argparse

from live.executor import StrategyExecutor
from live.position_guard import PositionReadError
from strategies.momentum import MomentumStrategy


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--confirm", action="store_true", help="record the snapshot")
    args = p.parse_args()
    executor = StrategyExecutor(MomentumStrategy())
    held = executor._read_positions()
    try:
        executor._check_positions(held)
    except PositionReadError as exc:
        print(f"Blocked: {exc}\nThe broker reports: {held}")
        if args.confirm:
            print("Snapshot recorded:", executor.log_portfolio_snapshot(accept_vanished=True))
        else:
            print("If that is right, run again with --confirm.")
        return
    print("Nothing is missing; no override needed.")


if __name__ == "__main__":
    main()

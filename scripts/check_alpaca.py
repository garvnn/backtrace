"""
Alpaca connectivity check: confirms credentials work and reports account state.

Read-only — places no orders. Run from the project root:
    python -m scripts.check_alpaca
"""

import sys

from live.settings import alpaca_keys


def main():
    try:
        api_key, secret_key = alpaca_keys()
    except ValueError as exc:
        print(exc)
        return 1

    from alpaca.trading.client import TradingClient

    client = TradingClient(api_key, secret_key, paper=True)
    account = client.get_account()
    clock = client.get_clock()

    print("=" * 52)
    print("ALPACA PAPER ACCOUNT")
    print("=" * 52)
    print(f"Status:           {account.status}")
    print(f"Portfolio value:  ${float(account.portfolio_value):,.2f}")
    print(f"Equity:           ${float(account.equity):,.2f}")
    print(f"Cash:             ${float(account.cash):,.2f}")
    print(f"Buying power:     ${float(account.buying_power):,.2f}")
    # Ratio of buying_power to equity is the account's effective leverage. Live sizing
    # must key off cash/equity, not buying_power, or it will run at this multiple.
    equity = float(account.equity)
    if equity:
        print(f"Leverage (BP/eq): {float(account.buying_power) / equity:.2f}x")
    print(f"Shorting enabled: {account.shorting_enabled}")
    print("-" * 52)
    print(f"Market open now:  {clock.is_open}")
    print(f"Next open:        {clock.next_open}")
    print(f"Next close:       {clock.next_close}")
    print("=" * 52)
    return 0


if __name__ == "__main__":
    sys.exit(main())

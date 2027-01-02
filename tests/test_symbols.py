"""
Vendor symbol mapping. Yahoo spells BRK.B as BRK-B and returns an empty frame for the wrong
spelling instead of raising, so one stock of the ten had no backtest to compare against.
"""

from data.symbols import to_alpaca, to_yahoo


def test_class_share_symbols_map_to_yahoo():
    assert to_yahoo("BRK.B") == "BRK-B"
    assert to_yahoo("BF.B") == "BF-B"


def test_ordinary_symbols_are_unchanged():
    for sym in ("AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "UNH", "XOM", "SPY"):
        assert to_yahoo(sym) == sym, sym


def test_symbol_mapping_round_trips():
    for sym in ("AAPL", "BRK.B", "BF.B", "SPY"):
        assert to_alpaca(to_yahoo(sym)) == sym, sym


def test_symbol_mapping_normalises_case_and_whitespace():
    assert to_yahoo(" brk.b ") == "BRK-B"
    assert to_alpaca(" brk-b ") == "BRK.B"


def test_empty_symbol_is_not_an_error():
    assert to_yahoo("") == ""
    assert to_yahoo(None) is None


def test_whole_live_universe_maps_cleanly():
    """The scheduler's universe is the input that actually reaches the loader."""
    from live.scheduler import TOP_10_SPY

    for sym in TOP_10_SPY:
        mapped = to_yahoo(sym)
        assert "." not in mapped, f"{sym} -> {mapped} still carries Alpaca's class separator"
        assert to_alpaca(mapped) == sym, f"{sym} does not round-trip"

    # The one symbol in the universe that the mapping exists for.
    assert to_yahoo("BRK.B") == "BRK-B"

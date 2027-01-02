"""
Data loading functionality.
Downloads stock data from Yahoo Finance and caches it locally.
"""

import os
import pandas as pd
import yfinance as yf


from data.symbols import to_yahoo

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")

def load_data(ticker, start_date, end_date):
    """
    Load stock data for a given ticker and date range.
    
    Args:
        ticker: Stock ticker in canonical (Alpaca) form, e.g. 'AAPL', 'BRK.B'.
                Translated to Yahoo's spelling for the download; the cache is
                keyed on the canonical form so it matches the database.
        start_date: Start date as string 'YYYY-MM-DD'
        end_date: End date as string 'YYYY-MM-DD'

    Returns:
        DataFrame with OHLCV data
    """
    # Create cache directory if it doesn't exist
    os.makedirs(CACHE_DIR, exist_ok=True)
    
    # Check if data is already cached
    # Suffix _adj: auto-adjusted OHLC (split/dividend) for parity with live Alpaca adjustment=all
    cache_file = os.path.join(CACHE_DIR, f"{ticker}_{start_date}_{end_date}_adj.csv")
    
    df = None
    if os.path.exists(cache_file):
        print(f"Loading {ticker} from cache...")
        df = pd.read_csv(cache_file, index_col=0, parse_dates=True)
        df = df.apply(pd.to_numeric, errors='coerce')
    # An empty file was left by the version that cached failed downloads.
    if df is None or df.empty:
        # Yahoo spells class shares BRK-B where Alpaca spells them BRK.B, and
        # returns an empty frame rather than raising on a symbol it does not
        # know - so the dot form failed silently.
        yahoo_ticker = to_yahoo(ticker)
        print(f"Downloading {ticker} from Yahoo Finance...")
        df = yf.download(yahoo_ticker, start=start_date, end=end_date, progress=False, auto_adjust=True)

        # Flatten multi-index columns if they exist
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        # Yahoo answers a failed or unknown request with an empty frame, not an
        # error. Caching that made one bad minute permanent for the date range.
        if df.empty:
            print(f"No data for {ticker}; not cached")
            return df
        df.to_csv(cache_file)
        print(f"Saved to cache: {cache_file}")
    
    return df

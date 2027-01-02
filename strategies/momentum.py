"""
Momentum Strategy.
Buy assets with positive past returns.
"""


import pandas as pd

from strategies.base import Strategy


class MomentumStrategy(Strategy):
    def __init__(self, lookback_period=120):  # ~6 months
        super().__init__(name="Momentum")
        self.lookback_period = lookback_period
    
    def generate_signals(self, data):
        """
        Buy if past return is positive.
        Sell if past return is negative.
        """
        signals = pd.Series(0, index=data.index)
        
        # Calculate lookback returns
        returns = data['Close'].pct_change(periods=self.lookback_period)
        
        # 1 = long if positive momentum, 0 = flat otherwise
        signals[returns > 0] = 1
        
        return signals

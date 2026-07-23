"""Strategy 1: Mean reversion, for SPY and QQQ on 15-minute candles.

Go long when price is more than `entry_z` standard deviations below the
20-period SMA (expecting a revert up). Go short when price is more than
`entry_z` standard deviations above the mean (expecting a revert down).
Exit when price returns to the mean.
"""

from typing import Optional

import pandas as pd

from bot.models import Action, Position, Signal
from bot.utils import rolling_std, sma


class MeanReversionStrategy:
    def __init__(self, symbol: str, entry_z: float, lookback: int = 20):
        self.symbol = symbol
        self.entry_z = entry_z
        self.lookback = lookback

    def evaluate(self, bars: pd.DataFrame, position: Optional[Position]) -> Signal:
        closes = bars["close"]
        if len(closes) < self.lookback + 1:
            return Signal(Action.HOLD, "insufficient history for SMA/std")

        mean = sma(closes, self.lookback).iloc[-1]
        std = rolling_std(closes, self.lookback).iloc[-1]
        price = closes.iloc[-1]

        if pd.isna(mean) or pd.isna(std) or std == 0:
            return Signal(Action.HOLD, "flat or undefined std")

        z = (price - mean) / std

        if position is None:
            if z <= -self.entry_z:
                return Signal(Action.OPEN_LONG, f"{self.symbol} z={z:.2f} <= -{self.entry_z}")
            if z >= self.entry_z:
                return Signal(Action.OPEN_SHORT, f"{self.symbol} z={z:.2f} >= {self.entry_z}")
            return Signal(Action.HOLD, f"{self.symbol} z={z:.2f} within entry band")

        if position.side == "long" and price >= mean:
            return Signal(Action.CLOSE, f"{self.symbol} reverted to mean from long")
        if position.side == "short" and price <= mean:
            return Signal(Action.CLOSE, f"{self.symbol} reverted to mean from short")

        return Signal(Action.HOLD, f"{self.symbol} waiting for reversion, z={z:.2f}")

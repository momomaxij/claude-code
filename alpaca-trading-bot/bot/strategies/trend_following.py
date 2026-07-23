"""Strategy 3: Trend following, for GLD and USO on 4-hour candles.

Go long when the 50-period EMA crosses above the 200-period EMA. Exit (or
flip to short) when the 50 EMA crosses back below the 200 EMA. The trailing
stop (3x ATR) is managed by the risk manager / portfolio once a position is
open, not here.
"""

from typing import Optional

import pandas as pd

from bot.models import Action, Position, Signal
from bot.utils import ema


class TrendFollowingStrategy:
    def __init__(self, symbol: str, fast_period: int = 50, slow_period: int = 200):
        self.symbol = symbol
        self.fast_period = fast_period
        self.slow_period = slow_period

    def evaluate(self, bars: pd.DataFrame, position: Optional[Position]) -> Signal:
        closes = bars["close"]
        if len(closes) < self.slow_period + 2:
            return Signal(Action.HOLD, "insufficient history for 200 EMA")

        fast_ema = ema(closes, self.fast_period)
        slow_ema = ema(closes, self.slow_period)

        prev_fast, prev_slow = fast_ema.iloc[-2], slow_ema.iloc[-2]
        curr_fast, curr_slow = fast_ema.iloc[-1], slow_ema.iloc[-1]

        if pd.isna(prev_fast) or pd.isna(prev_slow):
            return Signal(Action.HOLD, "insufficient history for EMA cross")

        crossed_up = prev_fast <= prev_slow and curr_fast > curr_slow
        crossed_down = prev_fast >= prev_slow and curr_fast < curr_slow

        if crossed_up:
            if position is None or position.side == "short":
                return Signal(Action.OPEN_LONG, f"{self.symbol} 50 EMA crossed above 200 EMA")
            return Signal(Action.HOLD, f"{self.symbol} already long, bullish cross confirmed")

        if crossed_down:
            if position is None or position.side == "long":
                return Signal(Action.OPEN_SHORT, f"{self.symbol} 50 EMA crossed below 200 EMA")
            return Signal(Action.HOLD, f"{self.symbol} already short, bearish cross confirmed")

        return Signal(Action.HOLD, f"{self.symbol} no EMA cross this bar")

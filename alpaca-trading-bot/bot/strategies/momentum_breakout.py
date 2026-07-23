"""Strategy 2: Momentum breakout, for BTC/USD on 1-hour candles.

Go long on a breakout above the prior 20-period high, confirmed by volume at
least `volume_mult`x the prior 20-period average volume. Go short (or exit an
existing long) on a breakdown below the prior 20-period low with the same
volume confirmation. The trailing stop itself (2x ATR) is managed by the
risk manager / portfolio once a position is open, not here.

Note: Alpaca does not support short-selling crypto. This strategy still
*generates* OPEN_SHORT signals on a breakdown -- the portfolio layer decides
whether to actually route a short order or to just flatten an existing long,
based on `config.CRYPTO_SHORTING_ENABLED`.
"""

from typing import Optional

import pandas as pd

from bot.models import Action, Position, Signal
from bot.utils import rolling_avg_volume, rolling_high, rolling_low


class MomentumBreakoutStrategy:
    def __init__(self, symbol: str, lookback: int = 20, volume_mult: float = 1.5):
        self.symbol = symbol
        self.lookback = lookback
        self.volume_mult = volume_mult

    def evaluate(self, bars: pd.DataFrame, position: Optional[Position]) -> Signal:
        if len(bars) < self.lookback + 2:
            return Signal(Action.HOLD, "insufficient history for breakout levels")

        # Compare the latest closed bar against levels computed from the
        # bars *before* it, so the breakout is measured against the prior
        # 20-period range rather than a range that includes itself.
        prior = bars.iloc[:-1]
        period_high = rolling_high(prior["high"], self.lookback).iloc[-1]
        period_low = rolling_low(prior["low"], self.lookback).iloc[-1]
        avg_vol = rolling_avg_volume(prior["volume"], self.lookback).iloc[-1]

        last = bars.iloc[-1]
        price, vol = last["close"], last["volume"]

        if pd.isna(period_high) or pd.isna(period_low) or pd.isna(avg_vol):
            return Signal(Action.HOLD, "insufficient history for breakout levels")

        vol_confirmed = avg_vol > 0 and vol >= self.volume_mult * avg_vol
        breakout_up = price > period_high and vol_confirmed
        breakout_down = price < period_low and vol_confirmed

        if position is None:
            if breakout_up:
                return Signal(Action.OPEN_LONG, f"{self.symbol} broke above {period_high:.2f} on vol {vol:.2f}")
            if breakout_down:
                return Signal(Action.OPEN_SHORT, f"{self.symbol} broke below {period_low:.2f} on vol {vol:.2f}")
            return Signal(Action.HOLD, f"{self.symbol} inside range [{period_low:.2f}, {period_high:.2f}]")

        if position.side == "long" and breakout_down:
            return Signal(Action.CLOSE, f"{self.symbol} breakdown below {period_low:.2f}, exit long")
        if position.side == "short" and breakout_up:
            return Signal(Action.CLOSE, f"{self.symbol} breakout above {period_high:.2f}, exit short")

        return Signal(Action.HOLD, f"{self.symbol} holding {position.side}, no opposing signal")

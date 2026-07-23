"""Risk management shared by every strategy: ATR-based position sizing, the
hard stop loss, trailing stop parameters, and the SPY/QQQ -> BTC correlation
filter.

Position sizing rule: qty is chosen so that a 1 ATR adverse move costs
exactly `risk_per_trade_pct` of account equity. Since the position is sized
that way, placing the hard stop exactly 1 ATR from entry automatically caps
the loss at `risk_per_trade_pct` of equity -- "no exceptions" falls out of
the sizing math rather than being a separate rule to keep in sync.
"""

from typing import Dict, Optional

import pandas as pd

import config
from bot.models import Position
from bot.utils import atr as atr_series


class RiskManager:
    def __init__(
        self,
        risk_per_trade_pct: float = config.RISK_PER_TRADE_PCT,
        atr_period: int = config.ATR_PERIOD,
    ):
        self.risk_per_trade_pct = risk_per_trade_pct
        self.atr_period = atr_period

    def compute_atr(self, bars: pd.DataFrame) -> Optional[float]:
        series = atr_series(bars, self.atr_period)
        if series.empty:
            return None
        value = series.iloc[-1]
        if pd.isna(value) or value <= 0:
            return None
        return float(value)

    def position_size(
        self, equity: float, atr_value: float, asset_class: str
    ) -> float:
        """Qty such that qty * atr_value == equity * risk_per_trade_pct."""
        if atr_value is None or atr_value <= 0 or equity <= 0:
            return 0.0
        risk_dollars = equity * self.risk_per_trade_pct
        qty = risk_dollars / atr_value
        if asset_class == "equity":
            qty = float(int(qty))  # whole shares only
        else:
            qty = round(qty, 6)  # crypto supports fractional qty
        return max(qty, 0.0)

    def hard_stop_price(self, entry_price: float, side: str, atr_value: float) -> float:
        return entry_price - atr_value if side == "long" else entry_price + atr_value

    def trailing_atr_mult_for(self, strategy_name: str) -> Optional[float]:
        return {
            "momentum_breakout": config.MOMENTUM_TRAILING_ATR_MULT,
            "trend_following": config.TREND_TRAILING_ATR_MULT,
        }.get(strategy_name)

    def correlation_filter_blocks(
        self, symbol: str, side: str, open_positions: Dict[str, Position]
    ) -> bool:
        """True if opening `side` on `symbol` should be blocked because SPY
        and QQQ are both already long (avoid stacking risk-on exposure)."""
        if symbol != config.CORRELATION_FILTER_SYMBOL or side != "long":
            return False
        risk_on_longs = [
            s
            for s in config.RISK_ON_EQUITY_SYMBOLS
            if s in open_positions and open_positions[s].side == "long"
        ]
        return len(risk_on_longs) == len(config.RISK_ON_EQUITY_SYMBOLS)

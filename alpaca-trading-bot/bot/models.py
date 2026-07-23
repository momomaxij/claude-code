"""Shared data structures used across strategies, risk management, and portfolio."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class Action(Enum):
    OPEN_LONG = "open_long"
    OPEN_SHORT = "open_short"
    CLOSE = "close"
    HOLD = "hold"


@dataclass
class Signal:
    action: Action
    reason: str = ""


@dataclass
class Position:
    """An open position tracked locally alongside the broker's own records."""

    symbol: str
    side: str  # "long" or "short"
    qty: float
    entry_price: float
    entry_atr: float
    hard_stop_price: float
    opened_at: datetime
    trailing_atr_mult: Optional[float] = None  # None => no trailing stop for this strategy
    trailing_stop_price: Optional[float] = None
    extreme_price: Optional[float] = None  # highest price seen (long) / lowest (short)

    def update_trailing_stop(self, price: float) -> None:
        if self.trailing_atr_mult is None:
            return
        if self.side == "long":
            self.extreme_price = price if self.extreme_price is None else max(self.extreme_price, price)
            candidate = self.extreme_price - self.trailing_atr_mult * self.entry_atr
            self.trailing_stop_price = candidate if self.trailing_stop_price is None else max(
                self.trailing_stop_price, candidate
            )
        else:
            self.extreme_price = price if self.extreme_price is None else min(self.extreme_price, price)
            candidate = self.extreme_price + self.trailing_atr_mult * self.entry_atr
            self.trailing_stop_price = candidate if self.trailing_stop_price is None else min(
                self.trailing_stop_price, candidate
            )

    def stop_price(self) -> float:
        """Effective stop = the tighter of the hard stop and the trailing stop."""
        if self.trailing_stop_price is None:
            return self.hard_stop_price
        if self.side == "long":
            return max(self.hard_stop_price, self.trailing_stop_price)
        return min(self.hard_stop_price, self.trailing_stop_price)

    def is_stopped_out(self, price: float) -> bool:
        stop = self.stop_price()
        return price <= stop if self.side == "long" else price >= stop

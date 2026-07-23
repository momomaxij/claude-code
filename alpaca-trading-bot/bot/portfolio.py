"""Order execution, in-memory position tracking, and CSV trade/P&L logging.

Talks to Alpaca for account equity and order submission. Local `Position`
objects are the source of truth for stop levels (hard stop + trailing
stop) since Alpaca doesn't natively track ATR-based trailing stops for us.
"""

import csv
import logging
import os
import time
from datetime import datetime, timezone
from typing import Dict, Optional

from alpaca_trade_api.rest import REST, APIError

import config
from bot.models import Position

logger = logging.getLogger(__name__)

TRADE_FIELDS = [
    "timestamp",
    "instrument",
    "direction",
    "entry_price",
    "exit_price",
    "pnl",
    "position_size",
    "reason",
]

DAILY_PNL_FIELDS = ["date", "equity", "realized_pnl", "unrealized_pnl", "total_pnl"]


class Portfolio:
    def __init__(
        self,
        api: REST,
        trades_log_path: str = config.TRADES_LOG_PATH,
        daily_pnl_log_path: str = config.DAILY_PNL_LOG_PATH,
    ):
        self.api = api
        self.open_positions: Dict[str, Position] = {}
        self.trades_log_path = trades_log_path
        self.daily_pnl_log_path = daily_pnl_log_path
        self._ensure_csv(self.trades_log_path, TRADE_FIELDS)
        self._ensure_csv(self.daily_pnl_log_path, DAILY_PNL_FIELDS)

    @staticmethod
    def _ensure_csv(path: str, fields: list) -> None:
        if not os.path.exists(path):
            with open(path, "w", newline="") as f:
                csv.DictWriter(f, fieldnames=fields).writeheader()

    # --- account -----------------------------------------------------------
    def get_equity(self) -> float:
        account = self.api.get_account()
        return float(account.equity)

    # --- order execution -----------------------------------------------------
    def _time_in_force(self, asset_class: str) -> str:
        return "gtc" if asset_class == "crypto" else "day"

    def _submit_market_order(self, symbol: str, qty: float, side: str, asset_class: str) -> Optional[float]:
        """Submit a market order and return the fill price (best effort)."""
        try:
            order = self.api.submit_order(
                symbol=symbol,
                qty=qty,
                side=side,
                type="market",
                time_in_force=self._time_in_force(asset_class),
            )
        except APIError:
            logger.exception("Order submission failed for %s %s %s", side, qty, symbol)
            return None

        filled_price = self._await_fill(order.id)
        if filled_price is not None:
            return filled_price

        from bot.data import get_latest_price

        logger.warning("Order %s for %s did not report a fill price in time; using latest quote", order.id, symbol)
        return get_latest_price(self.api, symbol, asset_class)

    def _await_fill(self, order_id: str, timeout_s: float = 10.0, poll_s: float = 0.5) -> Optional[float]:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                order = self.api.get_order(order_id)
            except APIError:
                logger.exception("Failed to poll order %s", order_id)
                return None
            if order.status == "filled" and order.filled_avg_price:
                return float(order.filled_avg_price)
            if order.status in ("canceled", "expired", "rejected"):
                logger.error("Order %s ended with status %s", order_id, order.status)
                return None
            time.sleep(poll_s)
        return None

    # --- opening / closing ----------------------------------------------------
    def open_position(
        self,
        symbol: str,
        side: str,
        qty: float,
        asset_class: str,
        entry_atr: float,
        trailing_atr_mult: Optional[float],
    ) -> Optional[Position]:
        """Open a position sized by the caller (see RiskManager.position_size).
        The hard stop is derived here from the *actual* fill price, exactly 1
        ATR away, which is what keeps the loss capped at the intended
        risk_per_trade_pct of equity regardless of entry slippage."""
        if qty <= 0:
            logger.warning("Skipping %s %s: computed qty <= 0", side, symbol)
            return None

        if asset_class == "crypto" and side == "short" and not config.CRYPTO_SHORTING_ENABLED:
            logger.info("Skipping short %s: crypto shorting is disabled (not supported by Alpaca)", symbol)
            return None

        order_side = "buy" if side == "long" else "sell"
        fill_price = self._submit_market_order(symbol, qty, order_side, asset_class)
        if fill_price is None:
            logger.error("Could not confirm fill for opening %s %s; not tracking a position", side, symbol)
            return None

        hard_stop_price = fill_price - entry_atr if side == "long" else fill_price + entry_atr

        position = Position(
            symbol=symbol,
            side=side,
            qty=qty,
            entry_price=fill_price,
            entry_atr=entry_atr,
            hard_stop_price=hard_stop_price,
            opened_at=datetime.now(timezone.utc),
            trailing_atr_mult=trailing_atr_mult,
        )
        self.open_positions[symbol] = position
        logger.info(
            "Opened %s %s qty=%s @ %.4f hard_stop=%.4f", side, symbol, qty, fill_price, hard_stop_price
        )
        return position

    def close_position(self, symbol: str, asset_class: str, reason: str) -> None:
        position = self.open_positions.get(symbol)
        if position is None:
            return

        order_side = "sell" if position.side == "long" else "buy"
        fill_price = self._submit_market_order(symbol, position.qty, order_side, asset_class)
        if fill_price is None:
            logger.error("Could not confirm fill for closing %s; leaving position tracked open", symbol)
            return

        pnl = (
            (fill_price - position.entry_price) * position.qty
            if position.side == "long"
            else (position.entry_price - fill_price) * position.qty
        )

        self._log_trade(position, fill_price, pnl, reason)
        del self.open_positions[symbol]
        logger.info("Closed %s %s qty=%s @ %.4f pnl=%.2f (%s)", position.side, symbol, position.qty, fill_price, pnl, reason)

    # --- stop management ------------------------------------------------------
    def refresh_stops_and_close_if_hit(self, prices: Dict[str, float]) -> None:
        for symbol in list(self.open_positions.keys()):
            price = prices.get(symbol)
            if price is None:
                continue
            position = self.open_positions[symbol]
            position.update_trailing_stop(price)
            if position.is_stopped_out(price):
                asset_class = config.SYMBOLS[symbol]["asset_class"]
                self.close_position(symbol, asset_class, reason="stop_hit")

    # --- logging ----------------------------------------------------------------
    def _log_trade(self, position: Position, exit_price: float, pnl: float, reason: str) -> None:
        with open(self.trades_log_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
            writer.writerow(
                {
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "instrument": position.symbol,
                    "direction": position.side,
                    "entry_price": f"{position.entry_price:.6f}",
                    "exit_price": f"{exit_price:.6f}",
                    "pnl": f"{pnl:.2f}",
                    "position_size": position.qty,
                    "reason": reason,
                }
            )

    def log_daily_pnl(self, current_prices: Dict[str, float]) -> None:
        equity = self.get_equity()
        realized_pnl = self._sum_todays_realized_pnl()
        unrealized_pnl = 0.0
        for symbol, position in self.open_positions.items():
            price = current_prices.get(symbol)
            if price is None:
                continue
            unrealized_pnl += (
                (price - position.entry_price) * position.qty
                if position.side == "long"
                else (position.entry_price - price) * position.qty
            )

        with open(self.daily_pnl_log_path, "a", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=DAILY_PNL_FIELDS)
            writer.writerow(
                {
                    "date": datetime.now(timezone.utc).date().isoformat(),
                    "equity": f"{equity:.2f}",
                    "realized_pnl": f"{realized_pnl:.2f}",
                    "unrealized_pnl": f"{unrealized_pnl:.2f}",
                    "total_pnl": f"{realized_pnl + unrealized_pnl:.2f}",
                }
            )

    def _sum_todays_realized_pnl(self) -> float:
        if not os.path.exists(self.trades_log_path):
            return 0.0
        today = datetime.now(timezone.utc).date().isoformat()
        total = 0.0
        with open(self.trades_log_path, newline="") as f:
            for row in csv.DictReader(f):
                if row["timestamp"].startswith(today):
                    total += float(row["pnl"])
        return total

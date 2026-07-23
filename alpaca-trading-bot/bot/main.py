"""Entry point: wires strategies, risk management, and the portfolio
together and runs the continuous polling loop.

Each symbol has its own candle timeframe (15m / 1h / 4h). Rather than run
separate threads per timeframe, the loop polls every
`config.POLL_INTERVAL_SECONDS` and only re-evaluates a symbol's strategy
once a *new* closed bar for that timeframe is observed -- cheap, and
immune to clock drift. Stop-loss / trailing-stop checks run every tick
against the latest trade price, independent of bar close, since risk
management shouldn't wait for a candle to close.
"""

import logging
import time
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

import alpaca_trade_api as tradeapi
from alpaca_trade_api.rest import APIError

import config
from bot.data import fetch_bars, get_latest_price
from bot.models import Action, Position, Signal
from bot.portfolio import Portfolio
from bot.risk_manager import RiskManager
from bot.strategies.mean_reversion import MeanReversionStrategy
from bot.strategies.momentum_breakout import MomentumBreakoutStrategy
from bot.strategies.trend_following import TrendFollowingStrategy

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("bot.main")


def build_strategies() -> Tuple[Dict[str, object], Dict[str, str]]:
    strategies: Dict[str, object] = {}
    timeframes: Dict[str, str] = {}

    for symbol, meta in config.SYMBOLS.items():
        strategy_name = meta["strategy"]
        if strategy_name == "mean_reversion":
            strategies[symbol] = MeanReversionStrategy(
                symbol,
                entry_z=config.MEAN_REVERSION_ENTRY_Z[symbol],
                lookback=config.MEAN_REVERSION_LOOKBACK,
            )
            timeframes[symbol] = config.MEAN_REVERSION_TIMEFRAME
        elif strategy_name == "momentum_breakout":
            strategies[symbol] = MomentumBreakoutStrategy(
                symbol, lookback=config.MOMENTUM_LOOKBACK, volume_mult=config.MOMENTUM_VOLUME_MULT
            )
            timeframes[symbol] = config.MOMENTUM_TIMEFRAME
        elif strategy_name == "trend_following":
            strategies[symbol] = TrendFollowingStrategy(
                symbol, fast_period=config.TREND_FAST_EMA, slow_period=config.TREND_SLOW_EMA
            )
            timeframes[symbol] = config.TREND_TIMEFRAME
        else:
            raise ValueError(f"Unknown strategy '{strategy_name}' for {symbol}")

    return strategies, timeframes


def _safe_get_clock(api: tradeapi.REST):
    try:
        return api.get_clock()
    except Exception:
        logger.exception("Failed to fetch market clock; assuming equities market is closed")
        return None


def _equity_market_open(clock) -> bool:
    return bool(clock and clock.is_open)


def _handle_signal(
    portfolio: Portfolio,
    risk_manager: RiskManager,
    symbol: str,
    meta: dict,
    signal: Signal,
    bars,
    position: Optional[Position],
) -> None:
    if signal.action == Action.HOLD:
        return

    asset_class = meta["asset_class"]
    strategy_name = meta["strategy"]

    if signal.action == Action.CLOSE:
        logger.info("Signal CLOSE for %s: %s", symbol, signal.reason)
        portfolio.close_position(symbol, asset_class, reason=signal.reason)
        return

    desired_side = "long" if signal.action == Action.OPEN_LONG else "short"

    # Flip: close the opposing position first (e.g. trend-following crossover).
    if position is not None and position.side != desired_side:
        logger.info("Signal implies flip for %s: %s", symbol, signal.reason)
        portfolio.close_position(symbol, asset_class, reason=f"flip: {signal.reason}")
        position = None

    if position is not None:
        return  # already positioned in the desired direction

    if risk_manager.correlation_filter_blocks(symbol, desired_side, portfolio.open_positions):
        logger.info(
            "Correlation filter blocked %s long on %s: SPY & QQQ already both long", desired_side, symbol
        )
        return

    atr_value = risk_manager.compute_atr(bars)
    if atr_value is None:
        logger.warning("Skipping %s %s: ATR unavailable (insufficient history)", desired_side, symbol)
        return

    equity = portfolio.get_equity()
    qty = risk_manager.position_size(equity, atr_value, asset_class)
    if qty <= 0:
        logger.warning("Skipping %s %s: computed position size is 0", desired_side, symbol)
        return

    trailing_mult = risk_manager.trailing_atr_mult_for(strategy_name)
    logger.info("Signal %s for %s: %s (qty=%s, atr=%.4f)", desired_side, symbol, signal.reason, qty, atr_value)
    portfolio.open_position(
        symbol=symbol,
        side=desired_side,
        qty=qty,
        asset_class=asset_class,
        entry_atr=atr_value,
        trailing_atr_mult=trailing_mult,
    )


def run() -> None:
    config.validate()

    api = tradeapi.REST(
        key_id=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
        base_url=config.ALPACA_BASE_URL,
        api_version=config.ALPACA_API_VERSION,
    )

    risk_manager = RiskManager()
    portfolio = Portfolio(api)
    strategies, timeframes = build_strategies()
    last_bar_time: Dict[str, Optional[object]] = {symbol: None for symbol in config.SYMBOLS}
    last_pnl_log_date = None

    logger.info(
        "Starting bot: %s, polling every %ss",
        ", ".join(config.SYMBOLS.keys()),
        config.POLL_INTERVAL_SECONDS,
    )

    while True:
        loop_start = time.monotonic()
        try:
            clock = _safe_get_clock(api)
            equities_open = _equity_market_open(clock)

            current_prices: Dict[str, float] = {}
            for symbol, meta in config.SYMBOLS.items():
                if meta["asset_class"] == "equity" and not equities_open:
                    continue
                price = get_latest_price(api, symbol, meta["asset_class"])
                if price is not None:
                    current_prices[symbol] = price

            # Stops are checked every tick, independent of candle timeframe.
            portfolio.refresh_stops_and_close_if_hit(current_prices)

            for symbol, meta in config.SYMBOLS.items():
                asset_class = meta["asset_class"]
                if asset_class == "equity" and not equities_open:
                    continue

                bars = fetch_bars(api, symbol, timeframes[symbol], config.BAR_FETCH_LIMIT, asset_class)
                if bars.empty:
                    continue

                latest_bar_time = bars.index[-1]
                if last_bar_time[symbol] is not None and latest_bar_time <= last_bar_time[symbol]:
                    continue  # no new closed bar since last check
                last_bar_time[symbol] = latest_bar_time

                position = portfolio.open_positions.get(symbol)
                signal = strategies[symbol].evaluate(bars, position)
                logger.debug("%s -> %s (%s)", symbol, signal.action.value, signal.reason)
                _handle_signal(portfolio, risk_manager, symbol, meta, signal, bars, position)

            today = datetime.now(timezone.utc).date()
            if last_pnl_log_date != today:
                portfolio.log_daily_pnl(current_prices)
                last_pnl_log_date = today
                logger.info("Logged daily P&L snapshot for %s", today)

        except APIError as e:
            logger.error("Alpaca API error (will retry next cycle): %s", e)
        except (ConnectionError, TimeoutError) as e:
            logger.error("Network error talking to Alpaca (will retry next cycle): %s", e)
        except Exception:
            logger.exception("Unexpected error in main loop")

        elapsed = time.monotonic() - loop_start
        time.sleep(max(0.0, config.POLL_INTERVAL_SECONDS - elapsed))


if __name__ == "__main__":
    run()

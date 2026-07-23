"""Bar and quote fetching helpers, abstracting the equity vs. crypto API
differences in alpaca-trade-api."""

import logging
from typing import Optional

import pandas as pd
from alpaca_trade_api.rest import REST, TimeFrame, TimeFrameUnit

import config

logger = logging.getLogger(__name__)

_TIMEFRAMES = {
    "15Min": TimeFrame(15, TimeFrameUnit.Minute),
    "1Hour": TimeFrame(1, TimeFrameUnit.Hour),
    "4Hour": TimeFrame(4, TimeFrameUnit.Hour),
}


def parse_timeframe(timeframe_str: str) -> TimeFrame:
    if timeframe_str not in _TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {timeframe_str}")
    return _TIMEFRAMES[timeframe_str]


def fetch_bars(api: REST, symbol: str, timeframe_str: str, limit: int, asset_class: str) -> pd.DataFrame:
    """Return a dataframe of closed bars sorted oldest -> newest, indexed by
    timestamp, with open/high/low/close/volume columns."""
    timeframe = parse_timeframe(timeframe_str)
    try:
        if asset_class == "crypto":
            bars = api.get_crypto_bars(symbol, timeframe, limit=limit).df
        else:
            bars = api.get_bars(
                symbol, timeframe, limit=limit, adjustment="raw", feed=config.ALPACA_DATA_FEED
            ).df
    except Exception:
        logger.exception("Failed to fetch bars for %s", symbol)
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    if bars is None or bars.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])

    if "symbol" in bars.columns:
        bars = bars[bars["symbol"] == symbol]

    return bars.sort_index()


def get_latest_price(api: REST, symbol: str, asset_class: str) -> Optional[float]:
    try:
        if asset_class == "crypto":
            trade = api.get_latest_crypto_trade(symbol)
        else:
            trade = api.get_latest_trade(symbol)
        return float(trade.price)
    except Exception:
        logger.exception("Failed to fetch latest price for %s", symbol)
        return None

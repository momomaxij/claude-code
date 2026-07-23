"""Central configuration for the trading bot, loaded from environment variables."""

import os

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


# --- Alpaca credentials / endpoint -----------------------------------------
ALPACA_API_KEY = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "")
ALPACA_BASE_URL = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
ALPACA_API_VERSION = "v2"
# "iex" works on all account tiers; switch to "sip" if your account has that
# market data subscription.
ALPACA_DATA_FEED = os.getenv("ALPACA_DATA_FEED", "iex")

# --- Instruments -------------------------------------------------------------
# asset_class is "equity" or "crypto" -- drives order routing, time-in-force,
# and market-hours handling.
SYMBOLS = {
    "SPY": {"asset_class": "equity", "strategy": "mean_reversion"},
    "QQQ": {"asset_class": "equity", "strategy": "mean_reversion"},
    "BTC/USD": {"asset_class": "crypto", "strategy": "momentum_breakout"},
    "GLD": {"asset_class": "equity", "strategy": "trend_following"},
    "USO": {"asset_class": "equity", "strategy": "trend_following"},
}

# --- Strategy 1: Mean reversion (SPY, QQQ) -----------------------------------
MEAN_REVERSION_TIMEFRAME = "15Min"
MEAN_REVERSION_LOOKBACK = 20
MEAN_REVERSION_ENTRY_Z = {
    "SPY": 1.5,
    "QQQ": 1.8,
}

# --- Strategy 2: Momentum breakout (BTC/USD) ---------------------------------
MOMENTUM_TIMEFRAME = "1Hour"
MOMENTUM_LOOKBACK = 20
MOMENTUM_VOLUME_MULT = 1.5
MOMENTUM_TRAILING_ATR_MULT = 2.0

# Alpaca does not support short-selling crypto (no margin / borrow on crypto).
# Keep this False unless your account setup genuinely supports it -- if False,
# breakdown signals on a flat book are ignored instead of opening a short.
CRYPTO_SHORTING_ENABLED = _bool("CRYPTO_SHORTING_ENABLED", "False")

# --- Strategy 3: Trend following (GLD, USO) ----------------------------------
TREND_TIMEFRAME = "4Hour"
TREND_FAST_EMA = 50
TREND_SLOW_EMA = 200
TREND_TRAILING_ATR_MULT = 3.0

# --- Risk management ----------------------------------------------------------
ATR_PERIOD = 14
RISK_PER_TRADE_PCT = float(os.getenv("RISK_PER_TRADE_PCT", "0.01"))  # 1% of equity per 1 ATR
HARD_STOP_PCT_OF_EQUITY = RISK_PER_TRADE_PCT  # hard stop == the ATR-sized risk, no exceptions

# Symbols considered "risk-on equity beta" for the correlation filter.
RISK_ON_EQUITY_SYMBOLS = ["SPY", "QQQ"]
CORRELATION_FILTER_SYMBOL = "BTC/USD"

ALLOW_SHORT_EQUITIES = _bool("ALLOW_SHORT_EQUITIES", "True")

# --- Loop / scheduling ---------------------------------------------------------
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "60"))
BAR_FETCH_LIMIT = 250  # enough history for a 200-period EMA plus warmup

# --- Logging ---------------------------------------------------------------------
TRADES_LOG_PATH = os.getenv("TRADES_LOG_PATH", "trades.csv")
DAILY_PNL_LOG_PATH = os.getenv("DAILY_PNL_LOG_PATH", "daily_pnl.csv")


def validate() -> None:
    """Fail fast if required credentials are missing/placeholder."""
    missing = []
    if not ALPACA_API_KEY or ALPACA_API_KEY == "your_api_key_here":
        missing.append("ALPACA_API_KEY")
    if not ALPACA_SECRET_KEY or ALPACA_SECRET_KEY == "your_secret_key_here":
        missing.append("ALPACA_SECRET_KEY")
    if missing:
        raise RuntimeError(
            f"Missing/placeholder Alpaca credentials in .env: {', '.join(missing)}"
        )

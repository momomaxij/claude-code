# Alpaca Multi-Strategy Trading Bot

A Python bot that trades 5 instruments simultaneously on Alpaca Markets
(paper trading by default) using three independent strategy modules and a
shared ATR-based risk manager.

| Instrument | Strategy | Timeframe |
|---|---|---|
| SPY | Mean reversion (z=1.5) | 15-minute |
| QQQ | Mean reversion (z=1.8) | 15-minute |
| BTC/USD | Momentum breakout | 1-hour |
| GLD | Trend following (50/200 EMA) | 4-hour |
| USO | Trend following (50/200 EMA) | 4-hour |

## Project layout

```
config.py                       # env-driven configuration
bot/
  models.py                     # Signal / Position dataclasses
  utils.py                      # SMA, stdev, EMA, ATR, rolling high/low/volume
  data.py                       # bar/quote fetching (equities vs. crypto)
  risk_manager.py                # ATR position sizing, hard stop, trailing stop, correlation filter
  portfolio.py                  # order execution, position tracking, CSV logging
  main.py                       # continuous polling loop / entry point
  strategies/
    mean_reversion.py           # Strategy 1: SPY, QQQ
    momentum_breakout.py        # Strategy 2: BTC/USD
    trend_following.py          # Strategy 3: GLD, USO
.env / .env.example             # Alpaca credentials + tunables
requirements.txt
```

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in your Alpaca paper API key/secret
```

Run it:

```bash
python -m bot.main
```

## How it works

- **Mean reversion (SPY/QQQ):** 20-period SMA + stdev on 15m closes. Enters
  long/short when price is `entry_z` stdevs from the mean (1.5 for SPY, 1.8
  for QQQ), exits when price reverts back to the mean.
- **Momentum breakout (BTC/USD):** compares each new 1h close against the
  *prior* 20-period high/low; a breakout with volume >= 1.5x the prior
  20-period average volume opens a position (or closes an opposing one).
  **Alpaca does not support short-selling crypto** — see "Known
  limitations" below.
- **Trend following (GLD/USO):** 50/200 EMA crossover on 4h bars. A bullish
  cross opens/flips to long, a bearish cross opens/flips to short.

Every strategy's `evaluate(bars, position)` method is pure/stateless (no
side effects, no API calls) so it can be unit tested with synthetic bar
data — see the sanity checks used during development.

## Risk management

- **ATR-based sizing:** for every instrument, `qty = (equity * 1%) /
  ATR(14)`. A position is sized so that a full 1-ATR move against it costs
  exactly 1% of account equity — quiet instruments get bigger size,
  volatile ones get smaller size, and the dollar risk stays constant
  across all 5 instruments.
- **Hard stop:** placed exactly 1 ATR from the *actual fill price*. Because
  of the sizing rule above, this stop is mathematically always ~1% of
  equity — there's no separate "1%" rule to fall out of sync with sizing.
- **Trailing stop:** momentum breakout trails at 2x ATR, trend following
  trails at 3x ATR (measured from entry ATR, ratcheted in the trade's
  favor). Mean reversion has no trailing stop — it exits at the mean or the
  hard stop, whichever comes first. The effective stop used each tick is
  always the *tighter* of the hard stop and the trailing stop.
- **Correlation filter:** if SPY and QQQ are both already long, new long
  entries on BTC/USD are blocked, to avoid stacking risk-on exposure.
- Stops are checked every polling cycle using the latest trade price
  (independent of each strategy's candle timeframe), so a position isn't
  left exposed between candle closes.

## Execution loop

`bot/main.py` polls every `POLL_INTERVAL_SECONDS` (default 60s). Each
cycle:

1. Fetches the market clock; equities are only evaluated/traded while the
   market is open, crypto (BTC/USD) is evaluated 24/7.
2. Refreshes trailing stops and closes any position whose hard/trailing
   stop was hit, using the latest trade price.
3. For each symbol, fetches recent bars at its own timeframe and only
   re-evaluates the strategy when a *new* closed bar is observed (so a
   15-minute strategy doesn't re-fire every poll).
4. Applies the correlation filter and ATR-based sizing, then routes orders
   through `Portfolio`.
5. Once per UTC day, appends an equity/realized/unrealized P&L snapshot to
   `daily_pnl.csv`.

API/network errors (`APIError`, connection/timeout errors) are caught per
cycle and logged; the loop keeps running and retries on the next tick
rather than crashing.

## Logging

- `trades.csv` — one row per closed round-trip trade: timestamp,
  instrument, direction, entry price, exit price, P&L, position size,
  close reason.
- `daily_pnl.csv` — one row per day: date, equity, realized P&L,
  unrealized P&L, total P&L.

Both files are created with headers on first run if they don't exist, and
are git-ignored (they're runtime output, not source).

## Known limitations

- **No short crypto:** Alpaca's crypto trading is long-only (no margin/
  borrow). `CRYPTO_SHORTING_ENABLED` defaults to `False`; with it off, a
  breakdown signal on BTC/USD only closes an existing long — it does not
  open a short. Flip it in `.env` only if your account setup genuinely
  supports it.
- **Equity shorting** assumes your Alpaca account has margin/shorting
  enabled for SPY/QQQ/GLD/USO; if an order is rejected (e.g. not
  shortable, insufficient buying power), it's logged and skipped rather
  than retried blindly.
- **Data feed:** equity bars/quotes default to the IEX feed
  (`ALPACA_DATA_FEED=iex`), available on all account tiers. Switch to
  `sip` in `.env` if your account has that subscription.
- This is a reference implementation for a take-home/demo scope — it does
  not implement partial fills, order replace/cancel-on-timeout beyond a
  10s fill-poll, or multi-account/multi-broker support.

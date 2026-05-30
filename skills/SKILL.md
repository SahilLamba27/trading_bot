---
name: python-trading-bot
description: >
  Build, extend, or debug Python trading bot code for an automated stock/options trading system.
  Use this skill whenever the user asks to write, modify, or review any part of the trading bot —
  including signal logic (VWAP, candle patterns), strategy modules (0DTE spreads, futures, wheel),
  broker integrations (Alpaca, Interactive Brokers, Tradovate), risk management, backtesting,
  scheduling, or utility modules (logging, alerts). Also trigger when the user asks about
  architecture decisions, file structure, paper vs live trading mode, or how to wire modules together.
  This skill encodes the project's agreed conventions, risk rules, and design constraints so every
  file generated is consistent with the rest of the codebase.
---

# Python trading bot skill

This skill guides the generation of production-quality Python code for a fully automated,
multi-module trading bot. Every file must be consistent with the architecture, risk rules,
and conventions below. Do not deviate from these without explicit user instruction.

---

## Project architecture

```
trading_bot/
├── main.py                  # Entry point, scheduler, main loop
├── config.py                # API keys, risk parameters, instrument settings
├── signals/
│   ├── __init__.py
│   ├── vwap.py              # VWAP calculation from intraday bars
│   ├── candle.py            # 15-min opening range logic
│   └── overnight.py         # Overnight high/low for futures
├── strategy/
│   ├── __init__.py
│   ├── spreads.py           # 0DTE vertical spread entry/exit logic
│   └── futures.py           # MES/MNQ entry/exit logic
├── risk/
│   ├── __init__.py
│   └── manager.py           # Position sizing, daily loss limits, kill switch
├── brokers/
│   ├── __init__.py
│   ├── alpaca.py            # Alpaca API integration (options + paper trading)
│   └── tradovate.py         # Tradovate API integration (futures)
├── backtest/
│   ├── __init__.py
│   └── engine.py            # Historical backtesting framework
└── utils/
    ├── __init__.py
    ├── logger.py             # Trade logging
    └── alerts.py             # Notifications (email/SMS/Slack)
```

Every new file must include an `__init__.py` in its package directory.
Never write the entire bot in one monolithic script.

---

## Hard conventions — apply to every file

### Python version and style
- Target **Python 3.11+**
- Type hints on every function signature (arguments and return type)
- Docstrings on every class and public method (one-line for simple helpers, full for complex logic)
- `dataclasses` or `TypedDict` for structured data — no bare dicts passed between modules
- No wildcard imports (`from x import *`)
- Constants in `UPPER_SNAKE_CASE`, defined in `config.py` — never hardcoded in strategy files

### Dependencies — use only these unless user says otherwise
```
alpaca-py          # Alpaca broker SDK
pandas             # Bar/OHLCV data manipulation
numpy              # Numerical calculations
schedule           # Lightweight job scheduler for main loop
python-dotenv      # Load .env for API keys
requests           # HTTP calls where SDK doesn't cover
loguru             # Structured logging (replaces stdlib logging)
pytest             # Testing
```
If a new dependency is needed, flag it explicitly and add it to a `requirements.txt` comment block at the top of the relevant file.

### Error handling
- Wrap all broker API calls in `try/except` — network errors must never crash the bot
- On API failure: log the error with `loguru`, skip the trade, do NOT retry automatically (risk of duplicate orders)
- Use specific exception types — never bare `except:`
- All errors surface to the logger; critical errors also fire an alert via `utils/alerts.py`

### Logging
- Use `loguru` throughout — import as `from loguru import logger`
- Log every signal evaluation (direction, VWAP value, candle high/low, decision)
- Log every order attempt (symbol, strike, expiry, quantity, side, price)
- Log every fill (fill price, slippage vs mid)
- Log every exit (reason: take-profit / stop-loss / EOD / kill-switch)
- Log format: structured with timestamp, module name, and trade_id where applicable

### Paper vs live trading — THE MASTER SWITCH
`config.py` contains `LIVE_TRADING: bool = False`. This flag must be checked in **every** broker call. Paper trading uses Alpaca's paper endpoint; live uses the live endpoint. No broker call is ever made without checking this flag first. When `LIVE_TRADING = False`, log a clear `[PAPER]` prefix on every simulated order.

---

## Risk rules — bake into `risk/manager.py`, enforce everywhere

These are non-negotiable. Every strategy module must call the risk manager before placing any order.

| Rule | Value | Notes |
|------|-------|-------|
| Max risk per trade | 2% of account equity | For spreads: net debit × 100 × contracts ≤ 2% equity |
| Max trades per day | 3 | Counter resets at midnight ET |
| Daily kill switch | −5% account drawdown | Bot stops all trading for rest of day; logs reason |
| No overnight options | Always | 0DTE eliminates this; enforce as a check anyway |
| Futures stop-loss | Hard stop placed on entry | Never optional; order placed simultaneously with entry |
| No trading near macro events | 30 min before CPI, FOMC, NFP | Hard-coded economic calendar check |
| EOD close | 3:45 PM ET | All positions closed; no exceptions |

The `RiskManager` class must expose:
- `can_trade() -> bool` — checks kill switch + daily trade count
- `size_position(equity, max_risk_pct, max_loss_per_contract) -> int` — returns contract count
- `record_trade()` — increments daily counter
- `check_drawdown(current_equity, starting_equity) -> bool` — triggers kill switch if needed

---

## Signal logic — `signals/` modules

### VWAP (`signals/vwap.py`)
- Resets daily at 09:30 ET — never carry over prior day's VWAP
- Formula: `sum(typical_price × volume) / sum(volume)` where `typical_price = (high + low + close) / 3`
- Input: list of intraday bars (OHLCV) since market open
- Output: `float` VWAP value
- Also expose `price_vs_vwap(price, vwap) -> Literal["above", "below", "at"]` with a configurable threshold (default ±0.05%)

### 15-minute candle (`signals/candle.py`)
- Opening range = first bar from 09:30–09:45 ET
- Expose `OpeningRange` dataclass with `high`, `low`, `time`
- Expose `breakout_signal(price, opening_range) -> Literal["bullish", "bearish", "none"]`
  - bullish: price > opening range high
  - bearish: price < opening range low
  - none: price inside range

### Combined signal (`signals/__init__.py` or inline in `main.py`)
Decision logic at 09:45 ET and again at ~12:00 ET:
1. Get VWAP position (above/below)
2. Get breakout signal (bullish/bearish/none)
3. Both agree bullish → enter bull call spread
4. Both agree bearish → enter bear put spread
5. Conflict or none → no trade, log reason
6. Expose as `get_signal(bars) -> Literal["bull", "bear", "none"]`

---

## Strategy logic — `strategy/spreads.py`

### Spread selection
- Use Alpaca options chain to find 0DTE SPY calls/puts expiring today
- Bull call spread: buy call at ~0.40 delta, sell call at ~0.25 delta
- Bear put spread: buy put at ~0.40 delta, sell put at ~0.25 delta
- Filter: only liquid strikes with bid/ask spread ≤ $0.10
- Spread width: target 3–5 points

### Entry
- Send as a multi-leg order (single order, not two separate legs)
- Use limit order at midpoint of bid/ask
- If not filled within 60 seconds, cancel and log "no fill"

### Exit rules (check every 5 minutes after entry)
- Take profit: close when spread value reaches 50% of max profit
- Stop loss: close when spread has lost 100% of premium paid (value = ~$0)
- EOD: force close at 3:45 PM ET regardless

### Key classes/functions to expose
```python
@dataclass
class SpreadOrder:
    direction: Literal["bull", "bear"]
    buy_strike: float
    sell_strike: float
    expiry: date
    net_debit: float
    max_profit: float
    max_loss: float
    contracts: int

def select_spread(chain: OptionsChain, direction: str, equity: float) -> SpreadOrder
def place_spread(order: SpreadOrder, broker: AlpacaBroker) -> str  # returns order_id
def check_exit(position: SpreadOrder, current_value: float) -> Literal["hold", "take_profit", "stop_loss", "eod"]
```

---

## Scheduling — `main.py`

Run twice daily using the `schedule` library:
- **09:45 ET** — evaluate signal, place trade if conditions met
- **12:00 ET** — re-evaluate signal if no morning trade taken; place if conditions met
- **Every 5 min, 10:00–15:45 ET** — check exit conditions on open positions
- **15:45 ET** — force-close any remaining positions
- **16:00 ET** — EOD summary log (P&L, trades taken, kill-switch status)

The scheduler loop must be interruptible with SIGINT (Ctrl+C) and log a clean shutdown.

---

## Broker integration — `brokers/alpaca.py`

Use `alpaca-py` (the newer SDK, not the deprecated `alpaca-trade-api`).

Key methods to implement:
```python
class AlpacaBroker:
    def get_account() -> AccountInfo
    def get_bars(symbol, timeframe, start, end) -> list[Bar]
    def get_options_chain(symbol, expiry) -> OptionsChain
    def place_multileg_order(legs, qty, limit_price) -> str
    def get_position(order_id) -> PositionStatus
    def close_position(order_id) -> bool
    def get_equity() -> float
```

Paper vs live switching:
```python
BASE_URL = (
    "https://paper-api.alpaca.markets"
    if not config.LIVE_TRADING
    else "https://api.alpaca.markets"
)
```

---

## What to do when writing any module

1. Read this SKILL.md fully before writing a single line
2. Check which other modules the new file will import from — keep coupling minimal
3. Write the dataclasses / TypedDicts first, then the functions that use them
4. Include a `if __name__ == "__main__":` smoke test at the bottom of every module (not a full test — just enough to confirm imports work and the class can be instantiated)
5. After writing, list any new dependencies and add them to `requirements.txt`
6. Never hardcode API keys, strike prices, account sizes, or ticker symbols outside `config.py`

---

## Config structure (`config.py`) — always keep in sync

```python
# Master switch
LIVE_TRADING: bool = False

# Alpaca
ALPACA_API_KEY: str = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY: str = os.getenv("ALPACA_SECRET_KEY", "")

# Risk parameters
MAX_RISK_PCT: float = 0.02          # 2% per trade
MAX_TRADES_PER_DAY: int = 3
DAILY_LOSS_LIMIT_PCT: float = 0.05  # 5% kill switch
EOD_CLOSE_TIME: str = "15:45"       # ET

# Strategy parameters
UNDERLYING: str = "SPY"
TARGET_DELTA_BUY: float = 0.40
TARGET_DELTA_SELL: float = 0.25
MAX_BID_ASK_SPREAD: float = 0.10
TAKE_PROFIT_PCT: float = 0.50       # 50% of max profit
SIGNAL_TIMES: list[str] = ["09:45", "12:00"]  # ET

# Signal thresholds
VWAP_THRESHOLD_PCT: float = 0.0005  # ±0.05%
```

---

## Common pitfalls — avoid these

- **Timezone bugs**: All market times are Eastern. Use `zoneinfo.ZoneInfo("America/New_York")` — never assume UTC is ET.
- **0DTE expiry lookup**: Today's SPY options expire on the current trading date. On non-trading days the bot should not run. Add a market calendar check (`pandas_market_calendars` or a simple hardcoded holiday list).
- **Options chain size**: SPY has hundreds of strikes. Always filter to a narrow range (±5% of current price) before selecting strikes — don't iterate the full chain.
- **Multi-leg order atomicity**: Place both legs as a single multi-leg order. Never place leg 1, then leg 2 separately — you'll end up with a naked position if leg 2 fails.
- **Duplicate orders**: The scheduler may fire twice if the system clock drifts. Use a `already_traded_today: bool` flag in the main loop to prevent double entries.
- **API rate limits**: Alpaca paper API has rate limits. Add a small `time.sleep(0.2)` between polling calls in the exit-check loop.

# Trading Bot

A fully automated Python trading bot for testing and running intraday options strategies on US equities. The goal is a structured, modular framework for evaluating strategies in paper trading before considering live deployment.

**Paper trading is the default and must be explicitly overridden to go live.**

---

## Technology

| Layer | Tool |
|---|---|
| Language | Python 3.11+ |
| Broker & data | [Alpaca](https://alpaca.markets) via `alpaca-py` SDK |
| Scheduling | `schedule` library with Eastern Time awareness |
| Logging | `loguru` — structured, rotating log files |
| Data manipulation | `pandas`, `numpy` |
| Alerts | Slack webhook, SMTP email (optional) |
| Process management | macOS `launchd` (auto-start, auto-restart) |
| Config | `python-dotenv` — all secrets in `.env`, never hardcoded |

---

## Project structure

```
trading_bot/
├── main.py                  # Entry point, scheduler, session state
├── config.py                # All constants and environment variables
├── signals/                 # Market signal calculations
├── strategy/                # Strategy entry, exit, and order logic
├── risk/                    # Position sizing, kill switch, daily limits
├── brokers/                 # Alpaca API wrapper (paper + live)
├── utils/                   # Logging and alert utilities
├── sanity_check.py          # End-to-end verification script
└── requirements.txt
```

---

## Setup

### 1. Clone and create a virtual environment

```bash
git clone <your-repo-url>
cd trading_bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure credentials

```bash
cp .env.example .env
```

Edit `.env` and fill in your values:

```env
# Required — get from alpaca.markets (use paper trading keys to start)
ALPACA_API_KEY=your_key_here
ALPACA_SECRET_KEY=your_secret_here

# Optional — Slack alerts
SLACK_WEBHOOK_URL=https://hooks.slack.com/...

# Optional — email alerts
ALERT_EMAIL_FROM=you@example.com
ALERT_EMAIL_TO=you@example.com
SMTP_PASSWORD=your_app_password
```

### 3. Verify everything works

```bash
venv/bin/python sanity_check.py
```

This checks config, signal logic, risk manager, Alpaca API connectivity, Slack alerts, and logging. All checks must pass before running the bot.

### 4. Run manually

```bash
venv/bin/python main.py
```

The bot idles outside market hours and fires at the scheduled times. Press `Ctrl+C` for a clean shutdown.

### 5. Run as a background service (macOS)

To have the bot start automatically on login and restart if it crashes, register it with macOS `launchd`. Create a plist file in `~/Library/LaunchAgents/` pointing to `venv/bin/python3` and `main.py`, then load it with `launchctl load`.

Monitor live output:

```bash
tail -f logs/trading_bot.log
```

Stop the service:

```bash
launchctl unload ~/Library/LaunchAgents/<your-plist-name>.plist
```

---

## Paper vs live trading

`config.py` contains a single master switch:

```python
LIVE_TRADING: bool = False
```

When `False`, all orders go to Alpaca's paper trading endpoint and every log line is prefixed with `[PAPER]`. Set to `True` only when you have validated the strategy with paper trades and are ready to use real capital.

---

## Adding a new strategy

1. Create a new file in `strategy/`
2. Call `risk.can_trade()` and `risk.size_position()` before placing any order
3. Call `risk.record_trade()` after a successful fill
4. Add the signal evaluation to `main.py` at the appropriate scheduled time
5. Run `sanity_check.py` to confirm nothing is broken

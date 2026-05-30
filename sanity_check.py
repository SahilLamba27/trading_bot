"""Sanity check — run this before going live to verify every layer works.

Usage:
    venv/bin/python sanity_check.py

Checks:
  1. Config loads and LIVE_TRADING is False
  2. Signal logic produces correct output
  3. Risk manager blocks/allows trades correctly
  4. Alpaca paper API is reachable and credentials are valid
  5. Slack webhook fires (if configured)
  6. Logger writes to disk
"""
import sys
import os
from datetime import datetime, date
from zoneinfo import ZoneInfo

# Ensure we're running from the project root
sys.path.insert(0, os.path.dirname(__file__))

PASS = "  PASS"
FAIL = "  FAIL"
SKIP = "  SKIP"

errors: list[str] = []

def check(label: str, ok: bool, detail: str = "") -> None:
    if ok:
        print(f"{PASS}  {label}")
    else:
        print(f"{FAIL}  {label}{' — ' + detail if detail else ''}")
        errors.append(label)

print("\n=== Trading Bot Sanity Check ===\n")

# ---------------------------------------------------------------------------
# 1. Config
# ---------------------------------------------------------------------------
print("[1] Config")
try:
    import config
    check("LIVE_TRADING is False", config.LIVE_TRADING is False,
          "Set LIVE_TRADING=False before running sanity check")
    check("UNDERLYING is set", bool(config.UNDERLYING))
    check("ALPACA_API_KEY in env", bool(config.ALPACA_API_KEY),
          "Set ALPACA_API_KEY in .env")
    check("ALPACA_SECRET_KEY in env", bool(config.ALPACA_SECRET_KEY),
          "Set ALPACA_SECRET_KEY in .env")
    check("EOD_CLOSE_TIME is 15:45", config.EOD_CLOSE_TIME == "15:45")
except Exception as e:
    print(f"{FAIL}  Config import failed: {e}")
    errors.append("config import")

# ---------------------------------------------------------------------------
# 2. Signal logic
# ---------------------------------------------------------------------------
print("\n[2] Signal logic")
try:
    from signals.vwap import Bar, calculate_vwap, price_vs_vwap
    from signals.candle import OpeningRange, breakout_signal
    from signals import get_signal

    bars = [
        Bar(high=512, low=510, close=511, volume=100_000),
        Bar(high=513, low=511, close=512.5, volume=120_000),
        Bar(high=514, low=512, close=513, volume=80_000),
    ]
    vwap = calculate_vwap(bars)
    check("VWAP calculates", 510 < vwap < 514, f"got {vwap}")

    et = ZoneInfo("America/New_York")
    or_ = OpeningRange(high=513.5, low=510.2, time=datetime(2024, 1, 15, 9, 30, tzinfo=et))
    check("Breakout bullish above range", breakout_signal(514.0, or_) == "bullish")
    check("Breakout bearish below range", breakout_signal(509.0, or_) == "bearish")
    check("Breakout none inside range",   breakout_signal(511.5, or_) == "none")

    sig = get_signal(bars, or_, current_price=514.0)
    check("Combined signal → bull",  sig == "bull", f"got {sig}")
    # price=512.5: VWAP above (512.5 > 512.0) but inside opening range → conflict → none
    sig2 = get_signal(bars, or_, current_price=512.5)
    check("Combined signal → none (conflict)", sig2 == "none", f"got {sig2}")
except Exception as e:
    print(f"{FAIL}  Signal logic error: {e}")
    errors.append("signal logic")

# ---------------------------------------------------------------------------
# 3. Risk manager
# ---------------------------------------------------------------------------
print("\n[3] Risk manager")
try:
    from risk.manager import RiskManager

    rm = RiskManager(starting_equity=100_000)
    check("can_trade() True at start",       rm.can_trade())
    n = rm.size_position(equity=100_000, max_loss_per_contract=200.0)
    check("size_position returns 10 contracts", n == 10, f"got {n}")

    rm.record_trade(); rm.record_trade(); rm.record_trade()
    check("can_trade() False after 3 trades", not rm.can_trade())

    rm2 = RiskManager(starting_equity=100_000)
    check("Drawdown 4.9% → safe",    rm2.check_drawdown(95_100))
    check("Drawdown 5.1% → kill",    not rm2.check_drawdown(94_900))
    check("Kill switch active",      rm2.kill_switch_active)
except Exception as e:
    print(f"{FAIL}  Risk manager error: {e}")
    errors.append("risk manager")

# ---------------------------------------------------------------------------
# 4. Alpaca paper API
# ---------------------------------------------------------------------------
print("\n[4] Alpaca paper API")
if not config.ALPACA_API_KEY or not config.ALPACA_SECRET_KEY:
    print(f"{SKIP}  No API keys configured — add to .env and re-run")
else:
    try:
        from brokers.alpaca import AlpacaBroker
        broker = AlpacaBroker()
        acct = broker.get_account()
        check("Account reachable",       acct.equity > 0, f"equity={acct.equity}")
        check("Equity > $0",             acct.equity > 0)
        check("Paper mode active",       not config.LIVE_TRADING)

        # Use daily bars from last week — works outside market hours
        from datetime import timedelta
        from alpaca.data.timeframe import TimeFrame
        end_dt = datetime.now(config.ET) - timedelta(days=1)
        start_dt = end_dt - timedelta(days=7)
        bars = broker.get_bars(config.UNDERLYING, timeframe=TimeFrame.Day, start=start_dt, end=end_dt)
        check("get_bars returns data",   len(bars) > 0, f"got {len(bars)} bars")

        equity = broker.get_equity()
        check("get_equity() works",      equity == acct.equity)

        print(f"\n  Account equity: ${acct.equity:,.2f}")
        print(f"  Bars fetched:   {len(bars)}")
    except Exception as e:
        print(f"{FAIL}  Alpaca API error: {e}")
        errors.append("alpaca API")

# ---------------------------------------------------------------------------
# 5. Slack alert
# ---------------------------------------------------------------------------
print("\n[5] Slack alert")
if not config.SLACK_WEBHOOK_URL:
    print(f"{SKIP}  SLACK_WEBHOOK_URL not set — add to .env to test")
else:
    try:
        from utils.alerts import send_slack
        send_slack("Trading bot sanity check — this is a test message. If you see this, Slack alerts are working.")
        check("Slack webhook fired", True)
    except Exception as e:
        print(f"{FAIL}  Slack alert error: {e}")
        errors.append("slack alert")

# ---------------------------------------------------------------------------
# 6. Logger writes to disk
# ---------------------------------------------------------------------------
print("\n[6] Logger")
try:
    from utils.logger import setup_logging
    from loguru import logger
    setup_logging()
    logger.info("Sanity check log entry")
    import os
    log_exists = os.path.exists("logs/trading_bot.log")
    check("Log file created at logs/trading_bot.log", log_exists)
except Exception as e:
    print(f"{FAIL}  Logger error: {e}")
    errors.append("logger")

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print(f"\n{'='*34}")
if errors:
    print(f"FAILED — {len(errors)} check(s) need attention:")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("ALL CHECKS PASSED — bot is ready to run")
print()

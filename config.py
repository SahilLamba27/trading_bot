"""Central configuration — every constant lives here, nothing hardcoded elsewhere."""
import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Master switch — THE only place this is defined
# ---------------------------------------------------------------------------
LIVE_TRADING: bool = False

# ---------------------------------------------------------------------------
# Timezone
# ---------------------------------------------------------------------------
ET = ZoneInfo("America/New_York")

# ---------------------------------------------------------------------------
# Alpaca credentials (loaded from .env)
# ---------------------------------------------------------------------------
ALPACA_API_KEY: str = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY: str = os.getenv("ALPACA_SECRET_KEY", "")

ALPACA_PAPER_URL: str = "https://paper-api.alpaca.markets"
ALPACA_LIVE_URL: str = "https://api.alpaca.markets"
ALPACA_DATA_URL: str = "https://data.alpaca.markets"
# "iex" = free tier; "sip" = requires paid data subscription
ALPACA_DATA_FEED: str = os.getenv("ALPACA_DATA_FEED", "iex")

# ---------------------------------------------------------------------------
# Risk parameters
# ---------------------------------------------------------------------------
MAX_RISK_PCT: float = 0.02          # 2% of equity per trade
MAX_TRADES_PER_DAY: int = 3
DAILY_LOSS_LIMIT_PCT: float = 0.05  # 5% drawdown → kill switch
EOD_CLOSE_TIME: str = "15:45"       # ET — force-close all positions
EOD_SUMMARY_TIME: str = "16:00"     # ET — end-of-day P&L log

# ---------------------------------------------------------------------------
# Strategy parameters
# ---------------------------------------------------------------------------
UNDERLYING: str = "SPY"
TARGET_DELTA_BUY: float = 0.40
TARGET_DELTA_SELL: float = 0.25
MAX_BID_ASK_SPREAD: float = 0.10    # dollars
TAKE_PROFIT_PCT: float = 0.50       # 50% of max profit
STOP_LOSS_PCT: float = 1.00         # 100% of premium paid (value → 0)
MIN_SPREAD_WIDTH: float = 3.0       # points
MAX_SPREAD_WIDTH: float = 5.0       # points
FILL_TIMEOUT_SECONDS: int = 60      # cancel unfilled orders after this
STRIKE_FILTER_PCT: float = 0.05     # ±5% of current price for chain filter
SIGNAL_TIMES: list[str] = ["09:45", "12:00"]  # ET
EXIT_CHECK_INTERVAL_MINUTES: int = 5
EXIT_CHECK_START: str = "10:00"     # ET
EXIT_CHECK_END: str = "15:45"       # ET
MACRO_BLACKOUT_MINUTES: int = 30    # minutes before known macro events
API_POLL_SLEEP: float = 0.2         # seconds between polling calls

# ---------------------------------------------------------------------------
# Signal thresholds
# ---------------------------------------------------------------------------
VWAP_THRESHOLD_PCT: float = 0.0005  # ±0.05%

# ---------------------------------------------------------------------------
# Alert settings (optional — set in .env to enable)
# ---------------------------------------------------------------------------
SLACK_WEBHOOK_URL: str = os.getenv("SLACK_WEBHOOK_URL", "")
ALERT_EMAIL_FROM: str = os.getenv("ALERT_EMAIL_FROM", "")
ALERT_EMAIL_TO: str = os.getenv("ALERT_EMAIL_TO", "")
SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG_FILE: str = "logs/trading_bot.log"
LOG_ROTATION: str = "1 day"
LOG_RETENTION: str = "30 days"


if __name__ == "__main__":
    print(f"LIVE_TRADING = {LIVE_TRADING}")
    print(f"UNDERLYING   = {UNDERLYING}")
    print(f"MAX_RISK_PCT = {MAX_RISK_PCT}")
    print(f"ALPACA_API_KEY configured: {bool(ALPACA_API_KEY)}")

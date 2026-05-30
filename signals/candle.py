"""15-minute opening range signal (09:30–09:45 ET first bar)."""
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from loguru import logger

import config


@dataclass
class OpeningRange:
    """Captures the first 15-minute bar's high and low."""

    high: float
    low: float
    time: datetime  # timestamp of the bar open (09:30 ET)


def build_opening_range(bars_930_945: list) -> OpeningRange:
    """Construct an OpeningRange from one or more bars covering 09:30–09:45 ET.

    Args:
        bars_930_945: List of Bar objects (from signals.vwap) that fall in the
                      opening 15-minute window. Aggregates high/low across bars.

    Raises:
        ValueError: if bars list is empty.
    """
    if not bars_930_945:
        raise ValueError("No bars provided for opening range construction")

    high = max(b.high for b in bars_930_945)
    low = min(b.low for b in bars_930_945)
    # Use the timestamp of the first bar; caller supplies zoned datetimes
    time = getattr(bars_930_945[0], "timestamp", datetime.now(config.ET))
    or_ = OpeningRange(high=high, low=low, time=time)
    logger.debug(f"Opening range built: high={high:.2f} low={low:.2f} width={high - low:.2f}")
    return or_


def breakout_signal(
    price: float, opening_range: OpeningRange
) -> Literal["bullish", "bearish", "none"]:
    """Classify price relative to the opening range.

    Args:
        price: Current market price.
        opening_range: The 09:30–09:45 ET opening range.

    Returns:
        "bullish"  if price > opening_range.high
        "bearish"  if price < opening_range.low
        "none"     if price is inside the range
    """
    logger.debug(
        f"breakout_signal: price={price:.2f} OR[{opening_range.low:.2f}, {opening_range.high:.2f}]"
    )
    if price > opening_range.high:
        return "bullish"
    if price < opening_range.low:
        return "bearish"
    return "none"


if __name__ == "__main__":
    from datetime import datetime
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    or_ = OpeningRange(high=513.50, low=510.20, time=datetime(2024, 1, 15, 9, 30, tzinfo=et))
    for price in (514.0, 509.0, 511.5):
        sig = breakout_signal(price, or_)
        print(f"  price={price} → {sig}")
    print("candle.py smoke test passed")

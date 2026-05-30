"""Combined signal: VWAP position + 15-min breakout must agree."""
from typing import Literal

from loguru import logger

from signals.candle import OpeningRange, breakout_signal
from signals.vwap import Bar, calculate_vwap, price_vs_vwap


def get_signal(
    bars: list[Bar],
    opening_range: OpeningRange,
    current_price: float,
) -> Literal["bull", "bear", "none"]:
    """Combine VWAP and breakout signals into a single trade direction.

    Decision rules:
      VWAP above  + bullish breakout → "bull"
      VWAP below  + bearish breakout → "bear"
      Any conflict or neutral        → "none"

    Args:
        bars: All intraday 1-min bars since 09:30 ET (used for VWAP).
        opening_range: Opening range dataclass from candle.py.
        current_price: Latest traded price of the underlying.

    Returns:
        "bull" | "bear" | "none"
    """
    vwap = calculate_vwap(bars)
    vwap_pos = price_vs_vwap(current_price, vwap)
    breakout = breakout_signal(current_price, opening_range)

    logger.info(
        f"Signal eval | price={current_price:.2f} vwap={vwap:.2f} "
        f"vwap_pos={vwap_pos} breakout={breakout}"
    )

    if vwap_pos == "above" and breakout == "bullish":
        logger.info("Signal → BULL (VWAP above + bullish breakout)")
        return "bull"

    if vwap_pos == "below" and breakout == "bearish":
        logger.info("Signal → BEAR (VWAP below + bearish breakout)")
        return "bear"

    logger.info(f"Signal → NONE (conflict or neutral: vwap={vwap_pos}, breakout={breakout})")
    return "none"


__all__ = ["get_signal", "Bar", "OpeningRange"]

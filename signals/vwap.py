"""VWAP calculation from intraday OHLCV bars.

Resets daily — caller must pass only bars since 09:30 ET on the current trading day.
"""
from dataclasses import dataclass
from typing import Literal

from loguru import logger

import config


@dataclass
class Bar:
    """Single OHLCV bar (1-min or 5-min from broker)."""

    high: float
    low: float
    close: float
    volume: float
    open: float = 0.0


def calculate_vwap(bars: list[Bar]) -> float:
    """Return VWAP for the given bars.

    Formula: sum(typical_price × volume) / sum(volume)
    typical_price = (high + low + close) / 3
    Raises ValueError if bars is empty or total volume is zero.
    """
    if not bars:
        raise ValueError("Cannot calculate VWAP from empty bar list")

    total_volume = sum(b.volume for b in bars)
    if total_volume == 0:
        raise ValueError("Total volume is zero — cannot calculate VWAP")

    cumulative = sum(((b.high + b.low + b.close) / 3) * b.volume for b in bars)
    vwap = cumulative / total_volume
    logger.debug(f"VWAP calculated: {vwap:.4f} from {len(bars)} bars, total_vol={total_volume:,.0f}")
    return vwap


def price_vs_vwap(
    price: float,
    vwap: float,
    threshold_pct: float = config.VWAP_THRESHOLD_PCT,
) -> Literal["above", "below", "at"]:
    """Return whether price is above, below, or at VWAP within threshold.

    Args:
        price: Current market price.
        vwap: VWAP value.
        threshold_pct: Fraction of VWAP for the neutral band (default ±0.05%).

    Returns:
        "above" | "below" | "at"
    """
    if vwap == 0:
        raise ValueError("VWAP is zero — division by zero")

    diff_pct = (price - vwap) / vwap
    logger.debug(f"price_vs_vwap: price={price:.4f} vwap={vwap:.4f} diff={diff_pct:.6f} threshold=±{threshold_pct}")

    if diff_pct > threshold_pct:
        return "above"
    if diff_pct < -threshold_pct:
        return "below"
    return "at"


if __name__ == "__main__":
    sample_bars = [
        Bar(high=512.0, low=510.0, close=511.0, volume=100_000),
        Bar(high=513.0, low=511.0, close=512.5, volume=120_000),
        Bar(high=514.0, low=512.0, close=513.0, volume=80_000),
    ]
    vwap = calculate_vwap(sample_bars)
    print(f"VWAP: {vwap:.4f}")
    for price in (515.0, 511.5, 512.0):
        pos = price_vs_vwap(price, vwap)
        print(f"  price={price} vs VWAP → {pos}")
    print("vwap.py smoke test passed")

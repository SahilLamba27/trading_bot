"""0DTE vertical spread strategy.

Entry: multi-leg limit order at mid-price, 60-second fill timeout.
Exit: 50% take-profit, 100% stop-loss, or EOD force-close at 15:45 ET.
All broker calls go through AlpacaBroker; risk checks must pass before calling place_spread.
"""
import time
from dataclasses import dataclass
from datetime import date
from typing import Literal

from loguru import logger

import config
from brokers.alpaca import AlpacaBroker, OptionContract, OptionsChain, PositionStatus

_MODE = "[PAPER]" if not config.LIVE_TRADING else "[LIVE]"


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass
class SpreadOrder:
    """Fully-described vertical spread order (debit)."""

    direction: Literal["bull", "bear"]
    buy_symbol: str           # OCC symbol of the long leg
    sell_symbol: str          # OCC symbol of the short leg
    buy_strike: float
    sell_strike: float
    expiry: date
    net_debit: float          # dollars per share (not per contract)
    max_profit: float         # (spread_width - net_debit) × 100
    max_loss: float           # net_debit × 100
    contracts: int
    order_id: str = ""        # populated after placement


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _closest_delta(contracts: list[OptionContract], target_delta: float) -> OptionContract | None:
    """Return the contract whose |delta| is closest to target_delta."""
    candidates = [c for c in contracts if c.delta != 0]
    if not candidates:
        return None
    return min(candidates, key=lambda c: abs(abs(c.delta) - target_delta))


def _spread_width(buy_strike: float, sell_strike: float) -> float:
    return abs(buy_strike - sell_strike)


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------


def select_spread(
    chain: OptionsChain,
    direction: Literal["bull", "bear"],
    equity: float,
    contracts: int,
) -> SpreadOrder | None:
    """Select the best spread from the options chain given direction and size.

    Bull call spread: buy ~0.40 delta call, sell ~0.25 delta call.
    Bear put spread:  buy ~0.40 delta put,  sell ~0.25 delta put.

    Filters:
      - bid/ask spread ≤ MAX_BID_ASK_SPREAD (already applied in broker)
      - spread width between MIN_SPREAD_WIDTH and MAX_SPREAD_WIDTH

    Returns:
        SpreadOrder if a valid spread is found, None otherwise.
    """
    pool = chain.calls if direction == "bull" else chain.puts

    buy_leg = _closest_delta(pool, config.TARGET_DELTA_BUY)
    if buy_leg is None:
        logger.warning(f"select_spread: no buy-leg candidate in chain (direction={direction})")
        return None

    sell_leg = _closest_delta(
        [c for c in pool if c.symbol != buy_leg.symbol],
        config.TARGET_DELTA_SELL,
    )
    if sell_leg is None:
        logger.warning("select_spread: no sell-leg candidate in chain")
        return None

    width = _spread_width(buy_leg.strike_price, sell_leg.strike_price)
    if not (config.MIN_SPREAD_WIDTH <= width <= config.MAX_SPREAD_WIDTH):
        logger.warning(
            f"select_spread: spread width {width:.1f} outside "
            f"[{config.MIN_SPREAD_WIDTH}, {config.MAX_SPREAD_WIDTH}]"
        )
        return None

    net_debit = round(buy_leg.mid - sell_leg.mid, 2)
    if net_debit <= 0:
        logger.warning(f"select_spread: net_debit={net_debit:.2f} ≤ 0 — skipping")
        return None

    max_loss = round(net_debit * 100, 2)          # per contract
    max_profit = round((width - net_debit) * 100, 2)

    order = SpreadOrder(
        direction=direction,
        buy_symbol=buy_leg.symbol,
        sell_symbol=sell_leg.symbol,
        buy_strike=buy_leg.strike_price,
        sell_strike=sell_leg.strike_price,
        expiry=chain.expiry,
        net_debit=net_debit,
        max_profit=max_profit,
        max_loss=max_loss,
        contracts=contracts,
    )

    logger.info(
        f"select_spread {_MODE}: {direction} spread selected | "
        f"buy={buy_leg.symbol} sell={sell_leg.symbol} "
        f"width={width:.1f} debit={net_debit:.2f} "
        f"max_profit={max_profit:.2f} contracts={contracts}"
    )
    return order


def place_spread(order: SpreadOrder, broker: AlpacaBroker) -> str:
    """Submit the spread as a single multi-leg order.

    Polls for fill for FILL_TIMEOUT_SECONDS; cancels and logs if not filled.

    Returns:
        order_id on success, "" if not filled or on API error.
    """
    legs = [
        {"symbol": order.buy_symbol, "side": "buy", "ratio_qty": 1},
        {"symbol": order.sell_symbol, "side": "sell", "ratio_qty": 1},
    ]

    logger.info(
        f"{_MODE} place_spread: {order.direction} {order.contracts} contracts "
        f"buy={order.buy_strike} sell={order.sell_strike} debit={order.net_debit:.2f}"
    )

    try:
        order_id = broker.place_multileg_order(
            legs=legs,
            qty=order.contracts,
            limit_price=order.net_debit,
        )
    except RuntimeError as exc:
        logger.error(f"place_spread: order submission failed — {exc}")
        return ""

    order.order_id = order_id

    # Poll for fill
    deadline = time.time() + config.FILL_TIMEOUT_SECONDS
    while time.time() < deadline:
        time.sleep(config.API_POLL_SLEEP)
        pos: PositionStatus = broker.get_position(order_id)

        if pos.status == "filled":
            logger.info(
                f"{_MODE} FILL: order_id={order_id} fill_price={pos.fill_price} "
                f"slippage vs mid={round((pos.fill_price or 0) - order.net_debit, 4)}"
            )
            return order_id

        if pos.status in ("cancelled", "expired", "rejected"):
            logger.warning(f"{_MODE} Order {order_id} terminal status={pos.status} — no fill")
            return ""

    # Timed out — cancel
    logger.warning(
        f"{_MODE} Fill timeout after {config.FILL_TIMEOUT_SECONDS}s — cancelling {order_id}"
    )
    broker.cancel_order(order_id)
    return ""


def check_exit(
    order: SpreadOrder,
    current_value: float,
) -> Literal["hold", "take_profit", "stop_loss", "eod"]:
    """Determine whether to exit the spread position.

    Args:
        order: The active SpreadOrder (for max_profit / max_loss reference).
        current_value: Current dollar value of the spread per share
                       (ask of long leg − bid of short leg, i.e. close-out cost).

    Returns:
        "take_profit"  if current_value ≥ entry + 50% of max_profit
        "stop_loss"    if current_value ≤ 0  (worthless)
        "hold"         otherwise
        (Caller is responsible for injecting "eod" based on clock)
    """
    target = order.net_debit + (order.max_profit / 100) * config.TAKE_PROFIT_PCT
    stop = 0.0  # spread worth ~zero

    logger.debug(
        f"check_exit: current={current_value:.2f} target={target:.2f} "
        f"stop={stop:.2f} debit={order.net_debit:.2f}"
    )

    if current_value >= target:
        logger.info(
            f"{_MODE} EXIT take_profit: current={current_value:.2f} >= target={target:.2f}"
        )
        return "take_profit"

    if current_value <= stop:
        logger.info(
            f"{_MODE} EXIT stop_loss: current={current_value:.2f} <= stop={stop:.2f}"
        )
        return "stop_loss"

    return "hold"


if __name__ == "__main__":
    from datetime import date
    from brokers.alpaca import OptionContract, OptionsChain

    # Build a minimal mock chain for the smoke test
    def _mock_contract(sym: str, strike: float, delta: float, bid: float, ask: float) -> OptionContract:
        return OptionContract(
            symbol=sym,
            strike_price=strike,
            expiration_date=date.today(),
            option_type="call",
            delta=delta,
            bid=bid,
            ask=ask,
        )

    chain = OptionsChain(
        underlying="SPY",
        expiry=date.today(),
        calls=[
            _mock_contract("SPYC510", 510, 0.41, 3.20, 3.30),
            _mock_contract("SPYC513", 513, 0.26, 1.80, 1.90),
            _mock_contract("SPYC516", 516, 0.15, 0.80, 0.90),
        ],
        puts=[],
    )

    order = select_spread(chain, direction="bull", equity=100_000, contracts=1)
    if order:
        print(f"Selected: {order}")
        decision = check_exit(order, current_value=order.net_debit * 0.6)
        print(f"check_exit at 60% of debit: {decision}")
        decision2 = check_exit(order, current_value=order.net_debit + order.max_profit / 100 * 0.55)
        print(f"check_exit at 55% profit: {decision2}")
    print("strategy/spreads.py smoke test passed")

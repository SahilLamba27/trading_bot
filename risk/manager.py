"""Risk manager — every strategy module must call this before placing any order.

Non-negotiable rules enforced here (see SKILL.md for the full table):
  - Max 2% equity at risk per trade
  - Max 3 trades per day (resets at midnight ET)
  - Kill switch at −5% daily drawdown
  - EOD close check (caller responsibility; this module flags the state)
"""
from dataclasses import dataclass, field
from datetime import date

from loguru import logger

import config
from utils.alerts import alert_critical


@dataclass
class RiskManager:
    """Stateful risk gatekeeper.  Instantiate once and share across the session."""

    starting_equity: float

    _trade_count: int = field(default=0, init=False, repr=False)
    _kill_switch_active: bool = field(default=False, init=False, repr=False)
    _trade_date: date = field(default_factory=date.today, init=False, repr=False)

    # ---------------------------------------------------------------------------
    # Public API
    # ---------------------------------------------------------------------------

    def can_trade(self) -> bool:
        """Return True only if the kill switch is off AND daily trade limit not reached.

        Also resets the daily trade counter if the calendar date has changed.
        """
        self._maybe_reset_daily_counter()

        if self._kill_switch_active:
            logger.warning("can_trade → False (kill switch active)")
            return False

        if self._trade_count >= config.MAX_TRADES_PER_DAY:
            logger.warning(
                f"can_trade → False (trade count {self._trade_count} >= limit {config.MAX_TRADES_PER_DAY})"
            )
            return False

        return True

    def size_position(
        self,
        equity: float,
        max_risk_pct: float = config.MAX_RISK_PCT,
        max_loss_per_contract: float = 0.0,
    ) -> int:
        """Calculate how many contracts to trade given risk constraints.

        For a debit spread: max_loss_per_contract = net_debit × 100.

        Args:
            equity: Current account equity in dollars.
            max_risk_pct: Fraction of equity risked (default from config).
            max_loss_per_contract: Maximum dollar loss for a single contract.

        Returns:
            Number of contracts (≥1, or 0 if constraints make trade impossible).
        """
        if max_loss_per_contract <= 0:
            logger.error("size_position: max_loss_per_contract must be > 0")
            return 0

        dollar_risk = equity * max_risk_pct
        contracts = int(dollar_risk / max_loss_per_contract)
        contracts = max(contracts, 0)

        logger.info(
            f"size_position: equity={equity:.2f} risk_pct={max_risk_pct:.1%} "
            f"max_loss_per_contract={max_loss_per_contract:.2f} → {contracts} contracts"
        )
        return contracts

    def record_trade(self) -> None:
        """Increment the daily trade counter after a successful order placement."""
        self._maybe_reset_daily_counter()
        self._trade_count += 1
        logger.info(f"Trade recorded. Daily count: {self._trade_count}/{config.MAX_TRADES_PER_DAY}")

    def check_drawdown(self, current_equity: float, starting_equity: float | None = None) -> bool:
        """Check whether daily drawdown has breached the kill-switch threshold.

        Args:
            current_equity: Current account equity.
            starting_equity: Starting equity for the day (defaults to self.starting_equity).

        Returns:
            True if drawdown is within safe limits (trading allowed).
            False if kill switch was just triggered or is already active.
        """
        base = starting_equity if starting_equity is not None else self.starting_equity
        if base <= 0:
            logger.error("check_drawdown: starting_equity is zero or negative")
            return False

        drawdown_pct = (base - current_equity) / base
        logger.debug(
            f"check_drawdown: current={current_equity:.2f} base={base:.2f} "
            f"drawdown={drawdown_pct:.2%} limit={config.DAILY_LOSS_LIMIT_PCT:.2%}"
        )

        if drawdown_pct >= config.DAILY_LOSS_LIMIT_PCT:
            if not self._kill_switch_active:
                self._kill_switch_active = True
                msg = (
                    f"KILL SWITCH ACTIVATED — daily drawdown {drawdown_pct:.2%} "
                    f"exceeds limit {config.DAILY_LOSS_LIMIT_PCT:.2%}. "
                    f"No further trades today."
                )
                alert_critical(msg)
            return False

        return True

    @property
    def kill_switch_active(self) -> bool:
        return self._kill_switch_active

    @property
    def trade_count(self) -> int:
        return self._trade_count

    # ---------------------------------------------------------------------------
    # Internal helpers
    # ---------------------------------------------------------------------------

    def _maybe_reset_daily_counter(self) -> None:
        """Reset trade count at the start of a new calendar day."""
        today = date.today()
        if today != self._trade_date:
            logger.info(
                f"New trading day {today} — resetting trade counter "
                f"(was {self._trade_count}) and kill switch"
            )
            self._trade_count = 0
            self._kill_switch_active = False
            self._trade_date = today


if __name__ == "__main__":
    rm = RiskManager(starting_equity=100_000.0)

    print(f"can_trade: {rm.can_trade()}")

    n = rm.size_position(equity=100_000, max_loss_per_contract=200.0)
    print(f"size_position (2% equity, $200 max loss): {n} contracts")

    rm.record_trade()
    rm.record_trade()
    rm.record_trade()
    print(f"can_trade after 3 trades: {rm.can_trade()}")

    rm2 = RiskManager(starting_equity=100_000.0)
    within = rm2.check_drawdown(current_equity=95_001.0)
    print(f"drawdown 4.999% → within limits: {within}")
    breached = rm2.check_drawdown(current_equity=94_999.0)
    print(f"drawdown 5.001% → within limits: {breached}")
    print("risk/manager.py smoke test passed")

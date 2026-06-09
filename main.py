"""Entry point — scheduler, signal evaluation, exit loop, EOD close.

Schedule (all times Eastern):
  09:45 ET  — evaluate signal, place trade if conditions met
  12:00 ET  — re-evaluate if no morning trade taken
  10:00–15:45 ET every 5 min — check exit on open positions
  15:45 ET  — force-close all remaining positions
  16:00 ET  — EOD summary log
"""
import signal
import sys
import time
from datetime import datetime, date

import schedule
from loguru import logger

import config
from brokers.alpaca import AlpacaBroker
from risk.manager import RiskManager
from signals import Bar, OpeningRange, get_signal
from signals.candle import build_opening_range
from strategy.spreads import SpreadOrder, check_exit, place_spread, select_spread
from utils.alerts import alert_critical, alert_trade
from utils.logger import setup_logging

# ---------------------------------------------------------------------------
# Session state — reset at start of each trading day
# ---------------------------------------------------------------------------

broker: AlpacaBroker | None = None
risk: RiskManager | None = None

_active_spread: SpreadOrder | None = None
_already_traded_today: bool = False
_morning_signal_done: bool = False
_noon_signal_done: bool = False
_opening_range: OpeningRange | None = None
_starting_equity: float = 0.0
_running: bool = True
_session_date: date = date.min  # tracks which calendar day the session is for

_MODE = "[PAPER]" if not config.LIVE_TRADING else "[LIVE]"

# ---------------------------------------------------------------------------
# Timezone helpers
# ---------------------------------------------------------------------------


def _now_et() -> datetime:
    return datetime.now(config.ET)


def _et_time_str() -> str:
    return _now_et().strftime("%H:%M")


def _is_time(target: str, tolerance_sec: int = 90) -> bool:
    """Return True if current ET time is within tolerance_sec of target HH:MM."""
    now = _now_et()
    th, tm = map(int, target.split(":"))
    target_dt = now.replace(hour=th, minute=tm, second=0, microsecond=0)
    return abs((now - target_dt).total_seconds()) <= tolerance_sec


def _is_between(start: str, end: str) -> bool:
    """Return True if current ET time is between start and end (inclusive)."""
    now_str = _et_time_str()
    return start <= now_str <= end


# ---------------------------------------------------------------------------
# Session initialisation
# ---------------------------------------------------------------------------


def _init_session() -> None:
    """Initialise broker and risk manager for the trading day.

    Safe to call multiple times — resets state only when the calendar date has changed.
    """
    global broker, risk, _starting_equity, _already_traded_today
    global _morning_signal_done, _noon_signal_done, _active_spread, _opening_range
    global _session_date

    today = date.today()
    if today == _session_date:
        return  # already initialised for this day

    broker = AlpacaBroker()
    equity = broker.get_equity()
    risk = RiskManager(starting_equity=equity)
    _starting_equity = equity

    _already_traded_today = False
    _morning_signal_done = False
    _noon_signal_done = False
    _active_spread = None
    _opening_range = None
    _session_date = today

    logger.info(
        f"Session initialised {_MODE}: date={today} "
        f"starting_equity=${equity:,.2f}"
    )


# ---------------------------------------------------------------------------
# Signal evaluation
# ---------------------------------------------------------------------------


def _build_opening_range() -> OpeningRange | None:
    """Fetch the 09:30–09:45 bars and construct the opening range."""
    global _opening_range
    if _opening_range is not None:
        return _opening_range

    if broker is None:
        return None

    now_et = _now_et()
    start = now_et.replace(hour=9, minute=30, second=0, microsecond=0)

    try:
        raw = broker.get_bars(config.UNDERLYING, start=start)
        if not raw:
            logger.warning("_build_opening_range: no bars returned for 09:30–09:45")
            return None

        from signals.vwap import Bar as VwapBar
        bars = [VwapBar(high=b.high, low=b.low, close=b.close, volume=b.volume, open=b.open) for b in raw]
        # Attach timestamp attribute so build_opening_range can read it
        for vb, rb in zip(bars, raw):
            object.__setattr__(vb, "timestamp", rb.timestamp)

        _opening_range = build_opening_range(bars)  # type: ignore[arg-type]
        logger.info(
            f"Opening range: high={_opening_range.high:.2f} low={_opening_range.low:.2f}"
        )
        return _opening_range
    except Exception as exc:
        logger.error(f"_build_opening_range failed: {exc}")
        return None


def _evaluate_and_trade(label: str) -> None:
    """Run signal evaluation and place a spread if conditions are met."""
    global _active_spread, _already_traded_today

    if broker is None or risk is None:
        logger.error(f"{label}: broker/risk not initialised")
        return

    if _already_traded_today:
        logger.info(f"{label}: already traded today — skipping")
        return

    if not risk.can_trade():
        logger.info(f"{label}: risk manager blocked trade")
        return

    try:
        equity = broker.get_equity()
        risk.check_drawdown(equity)
        if not risk.can_trade():
            return

        # Fetch all intraday bars for VWAP
        now_et = _now_et()
        session_start = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        raw_bars = broker.get_bars(config.UNDERLYING, start=session_start)
        if not raw_bars:
            logger.warning(f"{label}: no intraday bars available — no trade")
            return

        from signals.vwap import Bar as VwapBar
        vwap_bars = [VwapBar(high=b.high, low=b.low, close=b.close, volume=b.volume) for b in raw_bars]
        current_price = raw_bars[-1].close

        or_ = _build_opening_range()
        if or_ is None:
            logger.warning(f"{label}: opening range unavailable — no trade")
            return

        direction = get_signal(vwap_bars, or_, current_price)
        if direction == "none":
            logger.info(f"{label}: signal=none — no trade")
            return

        # Chain + spread selection
        today = date.today()
        chain = broker.get_options_chain(config.UNDERLYING, today, current_price=current_price)

        contracts = risk.size_position(
            equity=equity,
            max_risk_pct=config.MAX_RISK_PCT,
            max_loss_per_contract=0.0,  # updated below
        )
        # Pre-select to determine max_loss per contract, then re-size
        candidate = select_spread(chain, direction, equity, contracts=1)
        if candidate is None:
            logger.warning(f"{label}: no valid spread found in chain")
            return

        contracts = risk.size_position(
            equity=equity,
            max_risk_pct=config.MAX_RISK_PCT,
            max_loss_per_contract=candidate.max_loss,
        )
        if contracts < 1:
            logger.warning(f"{label}: size_position returned 0 contracts — no trade")
            return

        order = select_spread(chain, direction, equity, contracts=contracts)
        if order is None:
            return

        order_id = place_spread(order, broker)
        if not order_id:
            logger.warning(f"{label}: spread not filled — no position taken")
            return

        _active_spread = order
        _already_traded_today = True
        risk.record_trade()
        alert_trade(
            f"{_MODE} {label} trade: {direction} spread "
            f"buy={order.buy_strike} sell={order.sell_strike} "
            f"debit={order.net_debit:.2f} contracts={contracts}"
        )

    except Exception as exc:
        logger.error(f"{label}: unexpected error — {exc}")
        alert_critical(f"{label} error: {exc}")


# ---------------------------------------------------------------------------
# Exit check
# ---------------------------------------------------------------------------


def _check_exits() -> None:
    """Evaluate exit conditions on the open spread position."""
    global _active_spread

    if _active_spread is None:
        return
    if broker is None:
        return

    if not _is_between(config.EXIT_CHECK_START, config.EXIT_CHECK_END):
        return

    try:
        # Fetch current mid-price of the spread (approximate via last price)
        # In production, use a proper quote for both legs
        pos = broker.get_position(_active_spread.order_id)
        if pos.status != "filled":
            logger.debug(f"Exit check: position status={pos.status} — skipping")
            return

        # Approximate current spread value from the position fill price
        # Caller should replace with live bid/ask of the spread in production
        current_value = pos.fill_price if pos.fill_price is not None else _active_spread.net_debit

        decision = check_exit(_active_spread, current_value)

        if decision == "hold":
            logger.debug(f"Exit check: hold — current={current_value:.2f}")
            return

        _close_spread(reason=decision)

    except Exception as exc:
        logger.error(f"_check_exits failed: {exc}")


def _close_spread(reason: str) -> None:
    """Close the active spread and log the exit."""
    global _active_spread

    if _active_spread is None or broker is None:
        return

    logger.info(f"{_MODE} Closing spread: reason={reason} order_id={_active_spread.order_id}")
    success = broker.close_position(_active_spread.order_id)
    if success:
        alert_trade(f"{_MODE} EXIT ({reason}): spread closed | order_id={_active_spread.order_id}")
        _active_spread = None
    else:
        logger.error(f"close_position failed for {_active_spread.order_id} — manual intervention needed")
        alert_critical(f"Failed to close position {_active_spread.order_id} — MANUAL CLOSE REQUIRED")


# ---------------------------------------------------------------------------
# Scheduled jobs
# ---------------------------------------------------------------------------


def job_morning_signal() -> None:
    global _morning_signal_done
    if not _is_time("09:45"):
        return
    _init_session()  # resets flags if date has changed
    if _morning_signal_done:
        return
    _morning_signal_done = True
    logger.info("=== 09:45 ET signal run ===")
    _evaluate_and_trade("09:45")


def job_noon_signal() -> None:
    global _noon_signal_done
    if not _is_time("12:00"):
        return
    _init_session()  # resets flags if date has changed
    if _noon_signal_done:
        return
    _noon_signal_done = True
    logger.info("=== 12:00 ET signal run ===")
    _evaluate_and_trade("12:00")


def job_exit_check() -> None:
    if not _is_between(config.EXIT_CHECK_START, config.EXIT_CHECK_END):
        return
    _check_exits()


def job_eod_close() -> None:
    if not _is_time(config.EOD_CLOSE_TIME):
        return
    logger.info(f"=== EOD force-close at {config.EOD_CLOSE_TIME} ET ===")
    if _active_spread is not None:
        _close_spread(reason="eod")


def job_eod_summary() -> None:
    if not _is_time(config.EOD_SUMMARY_TIME):
        return
    if broker is None or risk is None:
        return
    try:
        equity = broker.get_equity()
        pnl = equity - _starting_equity
        pnl_pct = pnl / _starting_equity if _starting_equity else 0
        logger.info(
            f"=== EOD SUMMARY {_MODE} ===\n"
            f"  Date:            {date.today()}\n"
            f"  Starting equity: ${_starting_equity:,.2f}\n"
            f"  Ending equity:   ${equity:,.2f}\n"
            f"  P&L:             ${pnl:+,.2f} ({pnl_pct:+.2%})\n"
            f"  Trades today:    {risk.trade_count}\n"
            f"  Kill switch:     {risk.kill_switch_active}\n"
            f"  Active position: {_active_spread is not None}"
        )
    except Exception as exc:
        logger.error(f"EOD summary failed: {exc}")


# ---------------------------------------------------------------------------
# SIGINT handler
# ---------------------------------------------------------------------------


def _handle_sigint(sig: int, frame: object) -> None:
    global _running
    logger.info("SIGINT received — shutting down cleanly")
    if _active_spread is not None:
        logger.warning("Active spread remains open — consider manual close")
    _running = False


# ---------------------------------------------------------------------------
# Scheduler wiring
# ---------------------------------------------------------------------------


def _build_schedule() -> None:
    """Wire all scheduled jobs to the schedule library."""
    # Run the dispatch tick every minute — each job gates on ET time internally
    schedule.every(1).minutes.do(job_morning_signal)
    schedule.every(1).minutes.do(job_noon_signal)
    schedule.every(config.EXIT_CHECK_INTERVAL_MINUTES).minutes.do(job_exit_check)
    schedule.every(1).minutes.do(job_eod_close)
    schedule.every(1).minutes.do(job_eod_summary)

    logger.info("Schedule wired:")
    logger.info("  09:45 ET    — morning signal")
    logger.info("  12:00 ET    — noon signal")
    logger.info(f"  every {config.EXIT_CHECK_INTERVAL_MINUTES}m ({config.EXIT_CHECK_START}–{config.EXIT_CHECK_END} ET) — exit checks")
    logger.info(f"  {config.EOD_CLOSE_TIME} ET — EOD force-close")
    logger.info(f"  {config.EOD_SUMMARY_TIME} ET — EOD summary")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    setup_logging()
    signal.signal(signal.SIGINT, _handle_sigint)

    logger.info(f"Trading bot starting {_MODE} | underlying={config.UNDERLYING}")

    _init_session()
    _build_schedule()

    logger.info("Entering scheduler loop — press Ctrl+C to stop")
    while _running:
        try:
            schedule.run_pending()
            time.sleep(10)
        except Exception as exc:
            logger.error(f"Scheduler loop error: {exc}")
            alert_critical(f"Scheduler loop error: {exc}")
            # Continue running — do not crash on transient errors

    logger.info("Trading bot stopped cleanly")


if __name__ == "__main__":
    main()

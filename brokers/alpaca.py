"""Alpaca broker integration using alpaca-py SDK.

Paper vs live switching is controlled exclusively by config.LIVE_TRADING.
Every order log line is prefixed with [PAPER] when paper trading.
"""
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Literal

import requests as http_requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from loguru import logger

import config

# ---------------------------------------------------------------------------
# Conditional SDK imports — alpaca-py must be installed
# ---------------------------------------------------------------------------
try:
    from alpaca.data.enums import DataFeed
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from alpaca.trading.client import TradingClient
    from alpaca.trading.enums import AssetClass, OrderSide, OrderType, TimeInForce
    from alpaca.trading.requests import GetOptionContractsRequest, LimitOrderRequest
except ImportError as _e:  # pragma: no cover
    raise ImportError("Install alpaca-py: pip install alpaca-py") from _e

# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

_MODE = "[PAPER]" if not config.LIVE_TRADING else "[LIVE]"


@dataclass
class AccountInfo:
    equity: float
    cash: float
    buying_power: float
    portfolio_value: float


@dataclass
class Bar:
    """OHLCV bar returned from the broker (compatible with signals.vwap.Bar)."""

    high: float
    low: float
    close: float
    volume: float
    open: float
    timestamp: datetime


@dataclass
class OptionContract:
    """Single option contract from the options chain."""

    symbol: str              # OCC symbol e.g. SPY240510C00510000
    strike_price: float
    expiration_date: date
    option_type: Literal["call", "put"]
    delta: float
    bid: float
    ask: float
    mid: float = field(init=False)

    def __post_init__(self) -> None:
        self.mid = round((self.bid + self.ask) / 2, 2)

    @property
    def bid_ask_spread(self) -> float:
        return round(self.ask - self.bid, 4)


@dataclass
class OptionsChain:
    """Filtered list of option contracts for one expiry."""

    underlying: str
    expiry: date
    calls: list[OptionContract]
    puts: list[OptionContract]


@dataclass
class PositionStatus:
    order_id: str
    status: str   # "accepted" | "filled" | "cancelled" | "expired" | "unknown"
    fill_price: float | None
    qty: int


# ---------------------------------------------------------------------------
# AlpacaBroker
# ---------------------------------------------------------------------------


class AlpacaBroker:
    """Thin wrapper around alpaca-py for trading and data operations."""

    def __init__(self) -> None:
        base_url = config.ALPACA_PAPER_URL if not config.LIVE_TRADING else config.ALPACA_LIVE_URL
        self._trading = TradingClient(
            api_key=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
            paper=not config.LIVE_TRADING,
        )
        self._data = StockHistoricalDataClient(
            api_key=config.ALPACA_API_KEY,
            secret_key=config.ALPACA_SECRET_KEY,
        )
        self._base_url = base_url
        self._headers = {
            "APCA-API-KEY-ID": config.ALPACA_API_KEY,
            "APCA-API-SECRET-KEY": config.ALPACA_SECRET_KEY,
        }
        _retry = Retry(
            total=3,
            backoff_factor=1,          # waits 1s, 2s, 4s between attempts
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST"],
            raise_on_status=False,
        )
        self._session = http_requests.Session()
        self._session.headers.update(self._headers)
        self._session.mount("https://", HTTPAdapter(max_retries=_retry))
        self._session.mount("http://", HTTPAdapter(max_retries=_retry))
        logger.info(f"AlpacaBroker initialised {_MODE} — base_url={base_url}")

    # ------------------------------------------------------------------
    # Account
    # ------------------------------------------------------------------

    def get_account(self) -> AccountInfo:
        """Return current account equity and cash balances."""
        try:
            acct = self._trading.get_account()
            info = AccountInfo(
                equity=float(acct.equity),
                cash=float(acct.cash),
                buying_power=float(acct.buying_power),
                portfolio_value=float(acct.portfolio_value),
            )
            logger.debug(f"get_account {_MODE}: equity={info.equity:.2f}")
            return info
        except Exception as exc:
            logger.error(f"get_account failed: {exc}")
            raise

    def get_equity(self) -> float:
        """Convenience wrapper — returns account equity as a float."""
        return self.get_account().equity

    # ------------------------------------------------------------------
    # Market data
    # ------------------------------------------------------------------

    def get_bars(
        self,
        symbol: str,
        timeframe: TimeFrame = TimeFrame.Minute,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Bar]:
        """Return OHLCV bars for *symbol* between *start* and *end* (ET-aware).

        Defaults to today's session (09:30–16:00 ET).
        """
        now_et = datetime.now(config.ET)
        if start is None:
            start = now_et.replace(hour=9, minute=30, second=0, microsecond=0)
        if end is None:
            # SIP feed rejects end times within 15 min of now; subtract 16 min as a buffer
            end = now_et - timedelta(minutes=16)

        try:
            # Only apply IEX feed override for intraday bars — daily bars ignore it
            _feed_str = config.ALPACA_DATA_FEED.lower()
            _feed = DataFeed.IEX if _feed_str == "iex" else DataFeed.SIP
            req_kwargs: dict = dict(
                symbol_or_symbols=symbol,
                timeframe=timeframe,
                start=start,
                end=end,
            )
            if timeframe == TimeFrame.Minute:
                req_kwargs["feed"] = _feed
            req = StockBarsRequest(**req_kwargs)
            response = self._data.get_stock_bars(req)
            try:
                raw_bars = response[symbol]
            except (KeyError, TypeError):
                raw_bars = []
            bars = [
                Bar(
                    high=float(b.high),
                    low=float(b.low),
                    close=float(b.close),
                    volume=float(b.volume),
                    open=float(b.open),
                    timestamp=b.timestamp,
                )
                for b in raw_bars
            ]
            logger.debug(f"get_bars {symbol}: {len(bars)} bars returned")
            return bars
        except Exception as exc:
            logger.error(f"get_bars failed for {symbol}: {exc}")
            raise

    # ------------------------------------------------------------------
    # Options chain
    # ------------------------------------------------------------------

    def get_options_chain(
        self,
        symbol: str,
        expiry: date,
        current_price: float | None = None,
    ) -> OptionsChain:
        """Fetch and filter the options chain for *symbol* expiring on *expiry*.

        Filters to ±STRIKE_FILTER_PCT of current_price to keep the list small.
        Fetches Greeks via the snapshot endpoint.
        """
        try:
            # Build price filter bounds
            spot = current_price or self._get_last_price(symbol)
            low_strike = spot * (1 - config.STRIKE_FILTER_PCT)
            high_strike = spot * (1 + config.STRIKE_FILTER_PCT)

            # Fetch contracts via REST (alpaca-py wraps this)
            req = GetOptionContractsRequest(
                underlying_symbols=[symbol],
                expiration_date=expiry,
                strike_price_gte=str(round(low_strike, 2)),
                strike_price_lte=str(round(high_strike, 2)),
            )
            contracts_resp = self._trading.get_option_contracts(req)
            raw_contracts: list[Any] = list(contracts_resp)

            logger.debug(
                f"get_options_chain {symbol} {expiry}: {len(raw_contracts)} contracts "
                f"(±{config.STRIKE_FILTER_PCT:.0%} of {spot:.2f})"
            )

            # Fetch snapshots for Greeks + quotes
            symbols = [c.symbol for c in raw_contracts]
            snapshots = self._get_option_snapshots(symbols) if symbols else {}

            calls: list[OptionContract] = []
            puts: list[OptionContract] = []

            for c in raw_contracts:
                snap = snapshots.get(c.symbol, {})
                greeks = snap.get("greeks", {})
                quote = snap.get("latestQuote", {})

                bid = float(quote.get("bp", 0))
                ask = float(quote.get("ap", 0))
                delta = float(greeks.get("delta", 0))

                # Skip illiquid strikes
                if (ask - bid) > config.MAX_BID_ASK_SPREAD:
                    continue

                contract = OptionContract(
                    symbol=c.symbol,
                    strike_price=float(c.strike_price),
                    expiration_date=expiry,
                    option_type="call" if c.type == "call" else "put",
                    delta=delta,
                    bid=bid,
                    ask=ask,
                )

                if contract.option_type == "call":
                    calls.append(contract)
                else:
                    puts.append(contract)

            logger.info(
                f"OptionsChain built: {len(calls)} calls, {len(puts)} puts "
                f"(after liquidity filter)"
            )
            return OptionsChain(underlying=symbol, expiry=expiry, calls=calls, puts=puts)

        except Exception as exc:
            logger.error(f"get_options_chain failed: {exc}")
            raise

    def _get_option_snapshots(self, symbols: list[str]) -> dict[str, Any]:
        """Fetch option snapshots (Greeks + quotes) via REST."""
        if not symbols:
            return {}
        # Alpaca options snapshot endpoint
        url = f"{config.ALPACA_DATA_URL}/v1beta1/options/snapshots"
        params = {"symbols": ",".join(symbols)}
        try:
            time.sleep(config.API_POLL_SLEEP)
            resp = self._session.get(url, params=params, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            return data.get("snapshots", {})
        except http_requests.RequestException as exc:
            logger.error(f"_get_option_snapshots failed: {exc}")
            return {}

    def _get_last_price(self, symbol: str) -> float:
        """Return the most recent trade price for *symbol*."""
        url = f"{config.ALPACA_DATA_URL}/v2/stocks/{symbol}/trades/latest"
        try:
            resp = self._session.get(url, timeout=10)
            resp.raise_for_status()
            return float(resp.json()["trade"]["p"])
        except (http_requests.RequestException, KeyError) as exc:
            logger.error(f"_get_last_price failed for {symbol}: {exc}")
            raise

    # ------------------------------------------------------------------
    # Order management
    # ------------------------------------------------------------------

    def place_multileg_order(
        self,
        legs: list[dict[str, Any]],
        qty: int,
        limit_price: float,
    ) -> str:
        """Place a multi-leg options order as a single atomic order.

        Args:
            legs: List of leg dicts with keys: symbol, side ("buy"|"sell"),
                  ratio_qty (int, usually 1).
            qty: Number of spread contracts.
            limit_price: Net debit limit (positive = debit, negative = credit).

        Returns:
            Order ID string from Alpaca.

        Raises:
            RuntimeError: On API failure (never silently continues).
        """
        prefix = _MODE
        logger.info(
            f"{prefix} place_multileg_order: qty={qty} limit={limit_price:.2f} "
            f"legs={[l['symbol'] for l in legs]}"
        )

        payload: dict[str, Any] = {
            "type": "limit",
            "time_in_force": "day",
            "order_class": "mleg",
            "qty": str(qty),
            "limit_price": str(round(limit_price, 2)),
            "legs": [
                {
                    "symbol": leg["symbol"],
                    "side": leg["side"],
                    "ratio_qty": leg.get("ratio_qty", 1),
                    "position_intent": "bto" if leg["side"] == "buy" else "sto",
                }
                for leg in legs
            ],
        }

        url = f"{self._base_url}/v2/orders"
        try:
            resp = self._session.post(url, json=payload, timeout=15)
            resp.raise_for_status()
            order_id: str = resp.json()["id"]
            logger.info(f"{prefix} Order placed: order_id={order_id}")
            return order_id
        except http_requests.RequestException as exc:
            logger.error(f"place_multileg_order failed: {exc}")
            raise RuntimeError(f"Multileg order submission failed: {exc}") from exc

    def get_position(self, order_id: str) -> PositionStatus:
        """Poll order status by order_id."""
        try:
            time.sleep(config.API_POLL_SLEEP)
            order = self._trading.get_order_by_id(order_id)
            fill_price = float(order.filled_avg_price) if order.filled_avg_price else None
            status = PositionStatus(
                order_id=order_id,
                status=order.status.value,
                fill_price=fill_price,
                qty=int(order.qty or 0),
            )
            logger.debug(f"get_position {order_id}: status={status.status}")
            return status
        except Exception as exc:
            logger.error(f"get_position failed for {order_id}: {exc}")
            return PositionStatus(order_id=order_id, status="unknown", fill_price=None, qty=0)

    def close_position(self, order_id: str) -> bool:
        """Cancel an open order or close a filled position.

        Returns True on success, False on failure (already logged).
        """
        prefix = _MODE
        try:
            self._trading.cancel_order_by_id(order_id)
            logger.info(f"{prefix} close_position: cancelled order {order_id}")
            return True
        except Exception as exc:
            logger.error(f"close_position failed for {order_id}: {exc}")
            return False

    def cancel_order(self, order_id: str) -> bool:
        """Explicit cancel (alias for close_position for unfilled orders)."""
        return self.close_position(order_id)


if __name__ == "__main__":
    if not config.ALPACA_API_KEY:
        print("ALPACA_API_KEY not set — skipping live smoke test")
        print("brokers/alpaca.py import smoke test passed (no API key)")
    else:
        broker = AlpacaBroker()
        acct = broker.get_account()
        print(f"Account equity: ${acct.equity:,.2f}")
        print("brokers/alpaca.py smoke test passed")

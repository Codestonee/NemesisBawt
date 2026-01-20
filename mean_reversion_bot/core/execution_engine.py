"""
Execution engine implementing maker-first order execution with anti-chase logic.
"""
import asyncio
import logging
from typing import Dict, Optional, List
from datetime import datetime, timezone
from enum import Enum

from .events import (
    Order, OrderSide, OrderType, OrderStatus, Signal, SignalType,
    Position, Trade, Event, EventType
)
from .event_bus import get_event_bus
from ..exchange.exchange_api import ExchangeAPI
from ..utils.helpers import generate_order_id, round_to_tick, round_to_lot

logger = logging.getLogger(__name__)


class ExecutionMode(Enum):
    """Execution strategy mode."""
    MAKER_FIRST = "maker_first"
    TAKER_ONLY = "taker_only"
    HYBRID = "hybrid"


class ExecutionEngine:
    """
    Smart order execution with maker-first strategy.

    Implements:
    - Post-only limit orders for maker rebates
    - Anti-chase logic to prevent buying into rallies
    - Order lifecycle management
    - Fill reconciliation
    """

    def __init__(
        self,
        exchange: ExchangeAPI,
        config: Dict
    ):
        self.exchange = exchange
        self.config = config
        self.exec_config = config.get('execution', {})

        # Execution parameters
        self.mode = ExecutionMode(self.exec_config.get('mode', 'maker_first'))
        self.maker_timeout = self.exec_config.get('maker_timeout_sec', 30)
        self.max_chase_pct = self.exec_config.get('max_chase_pct', 0.002)  # 0.2%
        self.max_slippage = self.exec_config.get('max_slippage_pct', 0.001)  # 0.1%

        # Order tracking
        self._pending_orders: Dict[str, Order] = {}
        self._filled_orders: Dict[str, Order] = {}

        # Market info cache
        self._tick_sizes: Dict[str, float] = {}
        self._lot_sizes: Dict[str, float] = {}

    async def initialize(self):
        """Initialize execution engine with market info."""
        for symbol in self.config.get('strategy', {}).get('symbols', ['BTCUSDT']):
            market = self.exchange.get_market_info(symbol)
            if market:
                self._tick_sizes[symbol] = market.get('precision', {}).get('price', 0.01)
                self._lot_sizes[symbol] = market.get('precision', {}).get('amount', 0.001)

    async def execute_signal(
        self,
        signal: Signal,
        quantity: float,
        stop_loss: float = None
    ) -> Optional[Order]:
        """
        Execute a trading signal.

        Args:
            signal: Trading signal to execute
            quantity: Position size to trade
            stop_loss: Stop loss price (optional)

        Returns:
            Filled Order if successful, None otherwise
        """
        symbol = signal.symbol
        side = OrderSide.BUY if signal.signal_type == SignalType.LONG else OrderSide.SELL

        # Round quantity to lot size
        lot_size = self._lot_sizes.get(symbol, 0.001)
        quantity = round_to_lot(quantity, lot_size)

        if quantity <= 0:
            logger.warning(f"Quantity too small after rounding: {quantity}")
            return None

        logger.info(f"Executing {side.value} {quantity} {symbol} @ ~{signal.price:.2f}")

        try:
            if self.mode == ExecutionMode.MAKER_FIRST:
                order = await self._execute_maker_first(symbol, side, quantity, signal.price)
            elif self.mode == ExecutionMode.TAKER_ONLY:
                order = await self._execute_taker(symbol, side, quantity)
            else:
                order = await self._execute_hybrid(symbol, side, quantity, signal.price)

            if order and order.status == OrderStatus.FILLED:
                # Publish fill event
                event_bus = get_event_bus()
                await event_bus.publish(Event(
                    event_type=EventType.ORDER_FILLED,
                    data={'order': order}
                ))

            return order

        except Exception as e:
            logger.error(f"Execution failed for {symbol}: {e}")
            return None

    async def _execute_maker_first(
        self,
        symbol: str,
        side: OrderSide,
        quantity: float,
        signal_price: float
    ) -> Optional[Order]:
        """
        Execute using maker-first strategy.

        1. Place post-only limit order at best price
        2. Wait for fill or timeout
        3. If not filled, check price chase
        4. Fall back to taker if acceptable

        Args:
            symbol: Trading pair symbol
            side: BUY or SELL
            quantity: Order quantity
            signal_price: Price when signal was generated

        Returns:
            Filled Order or None
        """
        # Get current orderbook
        orderbook = await self.exchange.fetch_orderbook(symbol, limit=5)

        # Calculate limit price (slightly inside the spread)
        tick_size = self._tick_sizes.get(symbol, 0.01)

        if side == OrderSide.BUY:
            # Place just above best bid
            limit_price = orderbook.best_bid + tick_size
            limit_price = round_to_tick(limit_price, tick_size)
        else:
            # Place just below best ask
            limit_price = orderbook.best_ask - tick_size
            limit_price = round_to_tick(limit_price, tick_size)

        # Place post-only limit order
        order = await self.exchange.create_order(
            symbol=symbol,
            side=side,
            order_type=OrderType.LIMIT,
            quantity=quantity,
            price=limit_price,
            params={'postOnly': True}
        )

        self._pending_orders[order.id] = order

        # Wait for fill
        filled_order = await self._wait_for_fill(order, symbol)

        if filled_order and filled_order.status == OrderStatus.FILLED:
            self._filled_orders[order.id] = filled_order
            del self._pending_orders[order.id]
            return filled_order

        # Order not filled - check if we should chase
        current_ticker = await self.exchange.fetch_ticker(symbol)
        current_price = current_ticker['last']

        price_moved_pct = abs(current_price - signal_price) / signal_price

        if price_moved_pct > self.max_chase_pct:
            # Price moved too much - cancel and abort
            await self.exchange.cancel_order(order.exchange_order_id, symbol)
            del self._pending_orders[order.id]
            logger.info(f"Order cancelled - price chased {price_moved_pct*100:.3f}%")
            return None

        # Cancel maker order and execute as taker
        await self.exchange.cancel_order(order.exchange_order_id, symbol)
        del self._pending_orders[order.id]

        logger.info(f"Maker order timed out, switching to taker")
        return await self._execute_taker(symbol, side, quantity)

    async def _execute_taker(
        self,
        symbol: str,
        side: OrderSide,
        quantity: float
    ) -> Optional[Order]:
        """
        Execute as market order (taker).

        Args:
            symbol: Trading pair symbol
            side: BUY or SELL
            quantity: Order quantity

        Returns:
            Filled Order or None
        """
        order = await self.exchange.create_order(
            symbol=symbol,
            side=side,
            order_type=OrderType.MARKET,
            quantity=quantity
        )

        if order.status == OrderStatus.FILLED:
            self._filled_orders[order.id] = order

        return order

    async def _execute_hybrid(
        self,
        symbol: str,
        side: OrderSide,
        quantity: float,
        signal_price: float
    ) -> Optional[Order]:
        """
        Execute using hybrid strategy (maker for entries, taker for exits).

        Args:
            symbol: Trading pair symbol
            side: BUY or SELL
            quantity: Order quantity
            signal_price: Signal price

        Returns:
            Filled Order or None
        """
        # Use maker for larger orders, taker for smaller
        notional = quantity * signal_price
        if notional > 100:  # Use maker for orders > $100
            return await self._execute_maker_first(symbol, side, quantity, signal_price)
        else:
            return await self._execute_taker(symbol, side, quantity)

    async def _wait_for_fill(
        self,
        order: Order,
        symbol: str,
        timeout: float = None
    ) -> Optional[Order]:
        """
        Wait for order to fill.

        Args:
            order: Order to monitor
            symbol: Trading pair symbol
            timeout: Maximum wait time (seconds)

        Returns:
            Updated Order
        """
        timeout = timeout or self.maker_timeout
        start_time = datetime.now(timezone.utc)
        check_interval = 1.0  # Check every second

        while True:
            elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
            if elapsed >= timeout:
                break

            try:
                updated_order = await self.exchange.fetch_order(
                    order.exchange_order_id,
                    symbol
                )

                if updated_order.status == OrderStatus.FILLED:
                    return updated_order
                elif updated_order.status in [OrderStatus.CANCELED, OrderStatus.REJECTED]:
                    return updated_order

            except Exception as e:
                logger.warning(f"Error checking order status: {e}")

            await asyncio.sleep(check_interval)

        return order

    async def close_position(
        self,
        position: Position,
        reason: str = "Signal exit"
    ) -> Optional[Order]:
        """
        Close an existing position.

        Args:
            position: Position to close
            reason: Reason for closing

        Returns:
            Filled Order or None
        """
        symbol = position.symbol
        quantity = position.quantity

        # Opposite side to close
        if position.side == OrderSide.BUY:
            close_side = OrderSide.SELL
        else:
            close_side = OrderSide.BUY

        logger.info(f"Closing position: {close_side.value} {quantity} {symbol} ({reason})")

        # Use taker for exits to ensure fill
        return await self._execute_taker(symbol, close_side, quantity)

    async def scale_out(
        self,
        position: Position,
        scale_pct: float = 0.5
    ) -> Optional[Order]:
        """
        Scale out of a position.

        Args:
            position: Position to scale out of
            scale_pct: Percentage to close (0.5 = 50%)

        Returns:
            Filled Order or None
        """
        close_qty = position.quantity * scale_pct
        close_qty = round_to_lot(close_qty, self._lot_sizes.get(position.symbol, 0.001))

        if close_qty <= 0:
            return None

        # Opposite side to close
        close_side = OrderSide.SELL if position.side == OrderSide.BUY else OrderSide.BUY

        logger.info(f"Scaling out {scale_pct*100:.0f}%: {close_side.value} {close_qty} {position.symbol}")

        return await self._execute_taker(position.symbol, close_side, close_qty)

    async def cancel_all_orders(self, symbol: str = None):
        """
        Cancel all pending orders.

        Args:
            symbol: Optional symbol filter
        """
        orders_to_cancel = []

        for order_id, order in self._pending_orders.items():
            if symbol is None or order.symbol == symbol:
                orders_to_cancel.append(order)

        for order in orders_to_cancel:
            try:
                await self.exchange.cancel_order(order.exchange_order_id, order.symbol)
                del self._pending_orders[order.id]
                logger.info(f"Cancelled order {order.id}")
            except Exception as e:
                logger.error(f"Failed to cancel order {order.id}: {e}")

    async def reconcile(self):
        """
        Reconcile internal state with exchange.
        Run periodically to catch missed fills.
        """
        try:
            # Fetch open orders from exchange
            exchange_orders = await self.exchange.fetch_open_orders()

            # Check for orders that completed without our knowledge
            for order_id, order in list(self._pending_orders.items()):
                exchange_order = next(
                    (o for o in exchange_orders if o.exchange_order_id == order.exchange_order_id),
                    None
                )

                if exchange_order is None:
                    # Order no longer open - fetch final status
                    try:
                        final_order = await self.exchange.fetch_order(
                            order.exchange_order_id,
                            order.symbol
                        )
                        if final_order.status == OrderStatus.FILLED:
                            self._filled_orders[order_id] = final_order
                            logger.info(f"Reconciled: Order {order_id} was filled")
                        del self._pending_orders[order_id]
                    except Exception as e:
                        logger.warning(f"Could not reconcile order {order_id}: {e}")

            # Check for unknown orders (shouldn't happen but safety check)
            our_order_ids = {o.exchange_order_id for o in self._pending_orders.values()}
            for exchange_order in exchange_orders:
                if exchange_order.exchange_order_id not in our_order_ids:
                    logger.warning(f"Unknown order found: {exchange_order.exchange_order_id}")
                    # Could cancel it here if desired

        except Exception as e:
            logger.error(f"Reconciliation failed: {e}")

    def get_pending_orders(self) -> List[Order]:
        """Get all pending orders."""
        return list(self._pending_orders.values())

    def get_filled_orders(self, limit: int = 50) -> List[Order]:
        """Get recent filled orders."""
        orders = list(self._filled_orders.values())
        return orders[-limit:]

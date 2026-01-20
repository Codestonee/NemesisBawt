"""
Exchange API wrapper using CCXT for unified exchange access.
"""
import asyncio
import ccxt.async_support as ccxt
import logging
from typing import Dict, List, Optional, Any
from datetime import datetime, timezone
import os

from ..core.events import (
    Candle, OrderbookSnapshot, Order, OrderSide, OrderType, OrderStatus, Trade
)
from ..utils.helpers import timestamp_to_datetime, generate_order_id

logger = logging.getLogger(__name__)


class ExchangeAPI:
    """
    Unified exchange API wrapper supporting multiple exchanges via CCXT.
    Primary support for Binance Spot.
    """

    def __init__(
        self,
        exchange_name: str = 'binance',
        api_key: str = None,
        api_secret: str = None,
        testnet: bool = False,
        paper_trading: bool = False
    ):
        self.exchange_name = exchange_name.lower()
        self.api_key = api_key or os.getenv('BINANCE_API_KEY')
        self.api_secret = api_secret or os.getenv('BINANCE_API_SECRET')
        self.testnet = testnet
        self.paper_trading = paper_trading
        self.exchange: ccxt.Exchange = None
        self._markets: Dict = {}
        self._ticker_cache: Dict = {}
        self._last_ticker_update: datetime = None

        # Paper trading state
        self._paper_balance: Dict[str, float] = {}
        self._paper_orders: Dict[str, Dict] = {}
        self._paper_trades: List[Dict] = []

    async def connect(self):
        """Initialize exchange connection."""
        exchange_class = getattr(ccxt, self.exchange_name, None)
        if exchange_class is None:
            raise ValueError(f"Unsupported exchange: {self.exchange_name}")

        config = {
            'apiKey': self.api_key,
            'secret': self.api_secret,
            'enableRateLimit': True,
            'options': {
                'defaultType': 'spot',
                'adjustForTimeDifference': True
            }
        }

        if self.testnet and self.exchange_name == 'binance':
            config['options']['defaultType'] = 'spot'
            config['urls'] = {
                'api': {
                    'public': 'https://testnet.binance.vision/api',
                    'private': 'https://testnet.binance.vision/api',
                }
            }
            # Use testnet credentials
            config['apiKey'] = os.getenv('BINANCE_TESTNET_API_KEY', self.api_key)
            config['secret'] = os.getenv('BINANCE_TESTNET_SECRET_KEY', self.api_secret)

        self.exchange = exchange_class(config)

        # Load markets
        await self.exchange.load_markets()
        self._markets = self.exchange.markets

        logger.info(f"Connected to {self.exchange_name} ({'testnet' if self.testnet else 'mainnet'})")

        if self.paper_trading:
            logger.info("Paper trading mode enabled")

    async def disconnect(self):
        """Close exchange connection."""
        if self.exchange:
            await self.exchange.close()
            logger.info(f"Disconnected from {self.exchange_name}")

    def get_market_info(self, symbol: str) -> Dict:
        """Get market information for a symbol."""
        return self._markets.get(symbol, {})

    def get_tick_size(self, symbol: str) -> float:
        """Get tick size (price precision) for a symbol."""
        market = self.get_market_info(symbol)
        return market.get('precision', {}).get('price', 0.01)

    def get_lot_size(self, symbol: str) -> float:
        """Get lot size (quantity precision) for a symbol."""
        market = self.get_market_info(symbol)
        return market.get('precision', {}).get('amount', 0.001)

    def get_min_notional(self, symbol: str) -> float:
        """Get minimum notional value for a symbol."""
        market = self.get_market_info(symbol)
        limits = market.get('limits', {})
        return limits.get('cost', {}).get('min', 10.0)

    async def fetch_balance(self) -> Dict[str, float]:
        """
        Fetch account balance.

        Returns:
            Dict mapping currency to free balance
        """
        if self.paper_trading:
            return self._paper_balance.copy()

        try:
            balance = await self.exchange.fetch_balance()
            result = {}
            for currency, data in balance.items():
                if isinstance(data, dict) and 'free' in data:
                    if data['free'] > 0:
                        result[currency] = data['free']
            return result
        except Exception as e:
            logger.error(f"Failed to fetch balance: {e}")
            raise

    async def fetch_ticker(self, symbol: str) -> Dict:
        """
        Fetch current ticker data.

        Returns:
            Dict with bid, ask, last, volume, etc.
        """
        try:
            ticker = await self.exchange.fetch_ticker(symbol)
            return {
                'symbol': symbol,
                'bid': ticker['bid'],
                'ask': ticker['ask'],
                'last': ticker['last'],
                'volume': ticker['baseVolume'],
                'quote_volume': ticker['quoteVolume'],
                'timestamp': timestamp_to_datetime(ticker['timestamp'])
            }
        except Exception as e:
            logger.error(f"Failed to fetch ticker for {symbol}: {e}")
            raise

    async def fetch_ohlcv(
        self,
        symbol: str,
        timeframe: str = '5m',
        limit: int = 200,
        since: int = None
    ) -> List[Candle]:
        """
        Fetch OHLCV candles.

        Args:
            symbol: Trading pair symbol
            timeframe: Candle timeframe (1m, 5m, 15m, 1h, etc.)
            limit: Number of candles to fetch
            since: Start timestamp in milliseconds

        Returns:
            List of Candle objects
        """
        try:
            ohlcv = await self.exchange.fetch_ohlcv(
                symbol, timeframe, since=since, limit=limit
            )

            candles = []
            for row in ohlcv:
                candle = Candle(
                    symbol=symbol,
                    timeframe=timeframe,
                    timestamp=timestamp_to_datetime(row[0]),
                    open=row[1],
                    high=row[2],
                    low=row[3],
                    close=row[4],
                    volume=row[5]
                )
                candles.append(candle)

            return candles
        except Exception as e:
            logger.error(f"Failed to fetch OHLCV for {symbol}: {e}")
            raise

    async def fetch_orderbook(self, symbol: str, limit: int = 20) -> OrderbookSnapshot:
        """
        Fetch current orderbook.

        Args:
            symbol: Trading pair symbol
            limit: Depth of orderbook

        Returns:
            OrderbookSnapshot object
        """
        try:
            book = await self.exchange.fetch_order_book(symbol, limit)

            return OrderbookSnapshot(
                symbol=symbol,
                timestamp=datetime.now(timezone.utc),
                bids=[(b[0], b[1]) for b in book['bids']],
                asks=[(a[0], a[1]) for a in book['asks']]
            )
        except Exception as e:
            logger.error(f"Failed to fetch orderbook for {symbol}: {e}")
            raise

    async def create_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        quantity: float,
        price: float = None,
        params: Dict = None
    ) -> Order:
        """
        Create a new order.

        Args:
            symbol: Trading pair symbol
            side: BUY or SELL
            order_type: MARKET or LIMIT
            quantity: Order quantity
            price: Order price (required for LIMIT)
            params: Additional parameters (postOnly, etc.)

        Returns:
            Order object
        """
        if self.paper_trading:
            return await self._paper_create_order(
                symbol, side, order_type, quantity, price, params
            )

        params = params or {}
        try:
            ccxt_side = side.value.lower()
            ccxt_type = order_type.value.lower()

            if order_type == OrderType.LIMIT:
                if params.get('postOnly'):
                    params['timeInForce'] = 'GTX'  # Post-only on Binance

                result = await self.exchange.create_limit_order(
                    symbol, ccxt_side, quantity, price, params
                )
            else:
                result = await self.exchange.create_market_order(
                    symbol, ccxt_side, quantity, params
                )

            order = Order(
                id=generate_order_id(),
                symbol=symbol,
                side=side,
                order_type=order_type,
                quantity=quantity,
                price=price,
                status=OrderStatus[result['status'].upper()],
                filled_quantity=result.get('filled', 0),
                average_price=result.get('average', price),
                exchange_order_id=result['id'],
                client_order_id=result.get('clientOrderId')
            )

            logger.info(f"Order created: {order.id} - {side.value} {quantity} {symbol} @ {price}")
            return order

        except Exception as e:
            logger.error(f"Failed to create order: {e}")
            raise

    async def cancel_order(self, order_id: str, symbol: str) -> bool:
        """
        Cancel an order.

        Args:
            order_id: Exchange order ID
            symbol: Trading pair symbol

        Returns:
            True if cancelled successfully
        """
        if self.paper_trading:
            return await self._paper_cancel_order(order_id)

        try:
            await self.exchange.cancel_order(order_id, symbol)
            logger.info(f"Order cancelled: {order_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to cancel order {order_id}: {e}")
            return False

    async def fetch_order(self, order_id: str, symbol: str) -> Order:
        """
        Fetch order status.

        Args:
            order_id: Exchange order ID
            symbol: Trading pair symbol

        Returns:
            Order object with current status
        """
        if self.paper_trading:
            return self._paper_orders.get(order_id)

        try:
            result = await self.exchange.fetch_order(order_id, symbol)

            return Order(
                id=order_id,
                symbol=symbol,
                side=OrderSide[result['side'].upper()],
                order_type=OrderType[result['type'].upper()],
                quantity=result['amount'],
                price=result.get('price'),
                status=OrderStatus[result['status'].upper()],
                filled_quantity=result.get('filled', 0),
                average_price=result.get('average'),
                exchange_order_id=result['id']
            )
        except Exception as e:
            logger.error(f"Failed to fetch order {order_id}: {e}")
            raise

    async def fetch_open_orders(self, symbol: str = None) -> List[Order]:
        """Fetch all open orders."""
        if self.paper_trading:
            return [
                o for o in self._paper_orders.values()
                if o.get('status') in ['NEW', 'OPEN', 'PARTIAL_FILLED']
                and (symbol is None or o.get('symbol') == symbol)
            ]

        try:
            orders = await self.exchange.fetch_open_orders(symbol)
            return [
                Order(
                    id=o['id'],
                    symbol=o['symbol'],
                    side=OrderSide[o['side'].upper()],
                    order_type=OrderType[o['type'].upper()],
                    quantity=o['amount'],
                    price=o.get('price'),
                    status=OrderStatus[o['status'].upper()],
                    filled_quantity=o.get('filled', 0),
                    exchange_order_id=o['id']
                )
                for o in orders
            ]
        except Exception as e:
            logger.error(f"Failed to fetch open orders: {e}")
            raise

    async def fetch_my_trades(
        self,
        symbol: str,
        since: int = None,
        limit: int = 50
    ) -> List[Trade]:
        """Fetch recent trades."""
        if self.paper_trading:
            return [
                t for t in self._paper_trades
                if t.get('symbol') == symbol
            ][-limit:]

        try:
            trades = await self.exchange.fetch_my_trades(symbol, since, limit)
            return [
                Trade(
                    id=t['id'],
                    symbol=symbol,
                    side=OrderSide[t['side'].upper()],
                    quantity=t['amount'],
                    price=t['price'],
                    fee=t['fee']['cost'] if t.get('fee') else 0,
                    fee_currency=t['fee']['currency'] if t.get('fee') else 'USDT',
                    timestamp=timestamp_to_datetime(t['timestamp']),
                    order_id=t['order'],
                    is_maker=t.get('takerOrMaker') == 'maker'
                )
                for t in trades
            ]
        except Exception as e:
            logger.error(f"Failed to fetch trades: {e}")
            raise

    # Paper trading methods
    def set_paper_balance(self, balances: Dict[str, float]):
        """Set initial paper trading balance."""
        self._paper_balance = balances.copy()
        logger.info(f"Paper trading balance set: {balances}")

    async def _paper_create_order(
        self,
        symbol: str,
        side: OrderSide,
        order_type: OrderType,
        quantity: float,
        price: float = None,
        params: Dict = None
    ) -> Order:
        """Create a paper trading order."""
        order_id = generate_order_id("PAPER")

        # Get current price if market order
        if order_type == OrderType.MARKET or price is None:
            ticker = await self.fetch_ticker(symbol)
            price = ticker['ask'] if side == OrderSide.BUY else ticker['bid']

        # Apply slippage for market orders
        if order_type == OrderType.MARKET:
            slippage = 0.0005  # 0.05%
            if side == OrderSide.BUY:
                price *= (1 + slippage)
            else:
                price *= (1 - slippage)

        # Check balance
        base, quote = symbol.replace('/', '').split('USDT')[0], 'USDT'
        if side == OrderSide.BUY:
            required = quantity * price
            if self._paper_balance.get(quote, 0) < required:
                raise ValueError(f"Insufficient {quote} balance")
            self._paper_balance[quote] -= required
            self._paper_balance[base] = self._paper_balance.get(base, 0) + quantity
        else:
            if self._paper_balance.get(base, 0) < quantity:
                raise ValueError(f"Insufficient {base} balance")
            self._paper_balance[base] -= quantity
            self._paper_balance[quote] = self._paper_balance.get(quote, 0) + (quantity * price)

        # Calculate fee
        fee = quantity * price * 0.001  # 0.1% fee
        self._paper_balance[quote] -= fee

        order = Order(
            id=order_id,
            symbol=symbol,
            side=side,
            order_type=order_type,
            quantity=quantity,
            price=price,
            status=OrderStatus.FILLED,
            filled_quantity=quantity,
            average_price=price,
            exchange_order_id=order_id
        )

        self._paper_orders[order_id] = order.__dict__

        # Record trade
        self._paper_trades.append({
            'id': f"trade_{order_id}",
            'symbol': symbol,
            'side': side.value,
            'quantity': quantity,
            'price': price,
            'fee': fee,
            'timestamp': datetime.now(timezone.utc)
        })

        logger.info(f"[PAPER] Order filled: {side.value} {quantity} {symbol} @ {price:.2f}")
        return order

    async def _paper_cancel_order(self, order_id: str) -> bool:
        """Cancel a paper trading order."""
        if order_id in self._paper_orders:
            self._paper_orders[order_id]['status'] = 'CANCELED'
            return True
        return False

"""
Real-time data feed using WebSocket and REST API polling.
"""
import asyncio
import json
import logging
import websockets
from typing import Dict, List, Callable, Optional
from datetime import datetime, timezone
from collections import deque

from ..core.events import Candle, OrderbookSnapshot, Event, EventType
from ..core.event_bus import get_event_bus
from ..utils.helpers import timestamp_to_datetime

logger = logging.getLogger(__name__)


class BinanceWebSocket:
    """
    WebSocket client for Binance market data.
    Handles candles, orderbook, and trades.
    """

    BASE_URL = "wss://stream.binance.com:9443/ws"
    TESTNET_URL = "wss://testnet.binance.vision/ws"

    def __init__(
        self,
        symbols: List[str],
        timeframe: str = '5m',
        testnet: bool = False,
        on_candle: Callable = None,
        on_orderbook: Callable = None
    ):
        self.symbols = [s.lower().replace('/', '') for s in symbols]
        self.timeframe = timeframe
        self.testnet = testnet
        self.on_candle = on_candle
        self.on_orderbook = on_orderbook

        self._ws = None
        self._running = False
        self._reconnect_delay = 1
        self._max_reconnect_delay = 60
        self._message_count = 0
        self._last_heartbeat = datetime.now(timezone.utc)

        # Candle buffers
        self._candle_buffers: Dict[str, deque] = {
            s: deque(maxlen=500) for s in self.symbols
        }

    @property
    def base_url(self) -> str:
        return self.TESTNET_URL if self.testnet else self.BASE_URL

    def _build_stream_url(self) -> str:
        """Build combined stream URL for all subscriptions."""
        streams = []
        for symbol in self.symbols:
            # Kline/candlestick stream
            streams.append(f"{symbol}@kline_{self.timeframe}")
            # Orderbook depth stream
            streams.append(f"{symbol}@depth20@100ms")

        return f"{self.base_url}/{'/'.join(streams)}"

    async def connect(self):
        """Connect to WebSocket and start processing messages."""
        self._running = True

        while self._running:
            try:
                url = self._build_stream_url()
                logger.info(f"Connecting to WebSocket: {url[:50]}...")

                async with websockets.connect(
                    url,
                    ping_interval=20,
                    ping_timeout=10,
                    close_timeout=5
                ) as ws:
                    self._ws = ws
                    self._reconnect_delay = 1
                    logger.info("WebSocket connected")

                    await self._process_messages()

            except websockets.exceptions.ConnectionClosed as e:
                logger.warning(f"WebSocket connection closed: {e}")
            except Exception as e:
                logger.error(f"WebSocket error: {e}")

            if self._running:
                logger.info(f"Reconnecting in {self._reconnect_delay}s...")
                await asyncio.sleep(self._reconnect_delay)
                self._reconnect_delay = min(
                    self._reconnect_delay * 2,
                    self._max_reconnect_delay
                )

    async def _process_messages(self):
        """Process incoming WebSocket messages."""
        async for message in self._ws:
            try:
                data = json.loads(message)
                self._message_count += 1
                self._last_heartbeat = datetime.now(timezone.utc)

                # Handle combined stream format
                if 'stream' in data:
                    stream = data['stream']
                    payload = data['data']

                    if '@kline_' in stream:
                        await self._handle_kline(payload)
                    elif '@depth' in stream:
                        await self._handle_depth(payload)
                else:
                    # Single stream format
                    if 'e' in data:
                        if data['e'] == 'kline':
                            await self._handle_kline(data)
                        elif data['e'] == 'depthUpdate':
                            await self._handle_depth(data)

            except json.JSONDecodeError as e:
                logger.warning(f"Failed to parse message: {e}")
            except Exception as e:
                logger.error(f"Error processing message: {e}", exc_info=True)

    async def _handle_kline(self, data: Dict):
        """Handle kline (candlestick) message."""
        try:
            k = data.get('k', data)
            symbol = k['s'].upper()

            candle = Candle(
                symbol=symbol,
                timeframe=k['i'],
                timestamp=timestamp_to_datetime(k['t']),
                open=float(k['o']),
                high=float(k['h']),
                low=float(k['l']),
                close=float(k['c']),
                volume=float(k['v'])
            )

            # Store in buffer
            symbol_key = symbol.lower()
            if symbol_key in self._candle_buffers:
                # Replace or append based on whether candle is closed
                is_closed = k.get('x', False)
                buffer = self._candle_buffers[symbol_key]

                if is_closed:
                    buffer.append(candle)
                elif buffer and buffer[-1].timestamp == candle.timestamp:
                    buffer[-1] = candle
                else:
                    buffer.append(candle)

            # Callback
            if self.on_candle:
                is_closed = k.get('x', False)
                await self._safe_callback(self.on_candle, candle, is_closed)

            # Publish event
            event_bus = get_event_bus()
            await event_bus.publish(Event(
                event_type=EventType.CANDLE,
                data={'candle': candle, 'is_closed': k.get('x', False)}
            ))

        except Exception as e:
            logger.error(f"Error handling kline: {e}")

    async def _handle_depth(self, data: Dict):
        """Handle orderbook depth message."""
        try:
            symbol = data.get('s', '').upper()
            if not symbol:
                # Extract from stream name in combined format
                return

            orderbook = OrderbookSnapshot(
                symbol=symbol,
                timestamp=datetime.now(timezone.utc),
                bids=[(float(b[0]), float(b[1])) for b in data.get('bids', data.get('b', []))],
                asks=[(float(a[0]), float(a[1])) for a in data.get('asks', data.get('a', []))]
            )

            # Callback
            if self.on_orderbook:
                await self._safe_callback(self.on_orderbook, orderbook)

            # Publish event
            event_bus = get_event_bus()
            await event_bus.publish(Event(
                event_type=EventType.ORDERBOOK,
                data={'orderbook': orderbook}
            ))

        except Exception as e:
            logger.error(f"Error handling depth: {e}")

    async def _safe_callback(self, callback: Callable, *args):
        """Safely execute callback (sync or async)."""
        try:
            result = callback(*args)
            if asyncio.iscoroutine(result):
                await result
        except Exception as e:
            logger.error(f"Callback error: {e}")

    def get_candle_buffer(self, symbol: str) -> List[Candle]:
        """Get buffered candles for a symbol."""
        symbol_key = symbol.lower().replace('/', '')
        return list(self._candle_buffers.get(symbol_key, []))

    async def disconnect(self):
        """Disconnect from WebSocket."""
        self._running = False
        if self._ws:
            await self._ws.close()
            logger.info("WebSocket disconnected")


class DataFeed:
    """
    Unified data feed combining WebSocket and REST API.
    """

    def __init__(
        self,
        exchange_api,
        symbols: List[str],
        timeframe: str = '5m',
        testnet: bool = False
    ):
        self.exchange = exchange_api
        self.symbols = symbols
        self.timeframe = timeframe
        self.testnet = testnet

        self._ws: BinanceWebSocket = None
        self._running = False
        self._candle_callbacks: List[Callable] = []
        self._orderbook_callbacks: List[Callable] = []

        # Latest data
        self._latest_candles: Dict[str, Candle] = {}
        self._latest_orderbooks: Dict[str, OrderbookSnapshot] = {}
        self._historical_candles: Dict[str, List[Candle]] = {}

    def on_candle(self, callback: Callable):
        """Register candle callback."""
        self._candle_callbacks.append(callback)

    def on_orderbook(self, callback: Callable):
        """Register orderbook callback."""
        self._orderbook_callbacks.append(callback)

    async def start(self):
        """Start the data feed."""
        logger.info(f"Starting data feed for {self.symbols}")
        self._running = True

        # Fetch historical candles first
        await self._fetch_historical_candles()

        # Start WebSocket
        self._ws = BinanceWebSocket(
            symbols=self.symbols,
            timeframe=self.timeframe,
            testnet=self.testnet,
            on_candle=self._handle_candle,
            on_orderbook=self._handle_orderbook
        )

        # Run WebSocket in background
        asyncio.create_task(self._ws.connect())

        logger.info("Data feed started")

    async def stop(self):
        """Stop the data feed."""
        self._running = False
        if self._ws:
            await self._ws.disconnect()
        logger.info("Data feed stopped")

    async def _fetch_historical_candles(self):
        """Fetch historical candles on startup."""
        for symbol in self.symbols:
            try:
                candles = await self.exchange.fetch_ohlcv(
                    symbol,
                    self.timeframe,
                    limit=300  # Get 300 candles for indicators
                )
                self._historical_candles[symbol] = candles
                logger.info(f"Fetched {len(candles)} historical candles for {symbol}")
            except Exception as e:
                logger.error(f"Failed to fetch historical candles for {symbol}: {e}")

    async def _handle_candle(self, candle: Candle, is_closed: bool):
        """Handle incoming candle update."""
        self._latest_candles[candle.symbol] = candle

        # Notify callbacks
        for callback in self._candle_callbacks:
            try:
                result = callback(candle, is_closed)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.error(f"Candle callback error: {e}")

    async def _handle_orderbook(self, orderbook: OrderbookSnapshot):
        """Handle incoming orderbook update."""
        self._latest_orderbooks[orderbook.symbol] = orderbook

        # Notify callbacks
        for callback in self._orderbook_callbacks:
            try:
                result = callback(orderbook)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.error(f"Orderbook callback error: {e}")

    def get_latest_candle(self, symbol: str) -> Optional[Candle]:
        """Get the latest candle for a symbol."""
        return self._latest_candles.get(symbol)

    def get_latest_orderbook(self, symbol: str) -> Optional[OrderbookSnapshot]:
        """Get the latest orderbook for a symbol."""
        return self._latest_orderbooks.get(symbol)

    def get_candles(self, symbol: str, limit: int = 200) -> List[Candle]:
        """
        Get candles for a symbol (historical + real-time).

        Args:
            symbol: Trading pair symbol
            limit: Maximum number of candles

        Returns:
            List of candles, most recent last
        """
        historical = self._historical_candles.get(symbol, [])

        # Get WebSocket buffer
        ws_candles = []
        if self._ws:
            ws_candles = self._ws.get_candle_buffer(symbol)

        # Merge historical and real-time
        all_candles = historical + ws_candles

        # Deduplicate by timestamp
        seen = set()
        unique_candles = []
        for c in all_candles:
            ts_key = c.timestamp.isoformat()
            if ts_key not in seen:
                seen.add(ts_key)
                unique_candles.append(c)

        # Sort by timestamp
        unique_candles.sort(key=lambda x: x.timestamp)

        return unique_candles[-limit:]

    @property
    def is_healthy(self) -> bool:
        """Check if data feed is healthy."""
        if not self._ws:
            return False

        # Check last heartbeat
        if self._ws._last_heartbeat:
            delta = (datetime.now(timezone.utc) - self._ws._last_heartbeat).total_seconds()
            return delta < 30  # 30 seconds timeout

        return False

"""
Event dataclasses for the event-driven architecture.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Dict, Any, List
from enum import Enum


class EventType(Enum):
    """Types of events in the system."""
    # Market data events
    CANDLE = "candle"
    ORDERBOOK = "orderbook"
    TRADE = "trade"

    # Signal events
    SIGNAL = "signal"

    # Order events
    ORDER_PLACED = "order_placed"
    ORDER_FILLED = "order_filled"
    ORDER_PARTIALLY_FILLED = "order_partially_filled"
    ORDER_CANCELED = "order_canceled"
    ORDER_REJECTED = "order_rejected"

    # Position events
    POSITION_OPENED = "position_opened"
    POSITION_CLOSED = "position_closed"
    POSITION_UPDATED = "position_updated"

    # Risk events
    RISK_LIMIT_REACHED = "risk_limit_reached"
    REGIME_CHANGE = "regime_change"
    CIRCUIT_BREAKER = "circuit_breaker"

    # System events
    SYSTEM_START = "system_start"
    SYSTEM_STOP = "system_stop"
    HEARTBEAT = "heartbeat"
    ERROR = "error"


class SignalType(Enum):
    """Trading signal types."""
    LONG = "LONG"
    SHORT = "SHORT"
    EXIT = "EXIT"
    HOLD = "HOLD"
    SCALE_OUT = "SCALE_OUT"


class OrderSide(Enum):
    """Order side."""
    BUY = "BUY"
    SELL = "SELL"


class OrderType(Enum):
    """Order type."""
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"


class OrderStatus(Enum):
    """Order status."""
    NEW = "NEW"
    PLACED = "PLACED"
    OPEN = "OPEN"
    PARTIAL_FILLED = "PARTIAL_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class RegimeType(Enum):
    """Market regime types."""
    RANGING = "RANGING"
    TRENDING_UP = "TRENDING_UP"
    TRENDING_DOWN = "TRENDING_DOWN"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    LOW_VOLATILITY = "LOW_VOLATILITY"
    UNKNOWN = "UNKNOWN"


@dataclass
class Event:
    """Base event class."""
    event_type: EventType
    timestamp: datetime = field(default_factory=datetime.utcnow)
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Candle:
    """OHLCV candle data."""
    symbol: str
    timeframe: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def mid(self) -> float:
        return (self.high + self.low) / 2

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def body_size(self) -> float:
        return abs(self.close - self.open)

    @property
    def range(self) -> float:
        return self.high - self.low


@dataclass
class OrderbookSnapshot:
    """Orderbook snapshot."""
    symbol: str
    timestamp: datetime
    bids: List[tuple]  # [(price, quantity), ...]
    asks: List[tuple]  # [(price, quantity), ...]

    @property
    def best_bid(self) -> float:
        return self.bids[0][0] if self.bids else 0.0

    @property
    def best_ask(self) -> float:
        return self.asks[0][0] if self.asks else 0.0

    @property
    def mid_price(self) -> float:
        return (self.best_bid + self.best_ask) / 2

    @property
    def spread(self) -> float:
        return (self.best_ask - self.best_bid) / self.mid_price if self.mid_price > 0 else 0.0

    @property
    def bid_volume(self) -> float:
        return sum(qty for _, qty in self.bids[:10])

    @property
    def ask_volume(self) -> float:
        return sum(qty for _, qty in self.asks[:10])

    @property
    def imbalance(self) -> float:
        """Orderbook imbalance: positive = bid-heavy, negative = ask-heavy."""
        total = self.bid_volume + self.ask_volume
        if total == 0:
            return 0.0
        return (self.bid_volume - self.ask_volume) / total

    def depth_at_pct(self, pct: float) -> tuple:
        """Get total depth within pct% of mid price."""
        if self.mid_price <= 0:
            return 0.0, 0.0

        threshold_bid = self.mid_price * (1 - pct)
        threshold_ask = self.mid_price * (1 + pct)

        bid_depth = sum(p * q for p, q in self.bids if p >= threshold_bid)
        ask_depth = sum(p * q for p, q in self.asks if p <= threshold_ask)

        return bid_depth, ask_depth


@dataclass
class Signal:
    """Trading signal."""
    symbol: str
    signal_type: SignalType
    timestamp: datetime
    price: float
    zscore: float
    rsi: float
    confirmations: int
    regime: RegimeType
    confidence: float = 0.0
    reason: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Order:
    """Order representation."""
    id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    quantity: float
    price: Optional[float]
    status: OrderStatus = OrderStatus.NEW
    filled_quantity: float = 0.0
    average_price: float = 0.0
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    exchange_order_id: Optional[str] = None
    client_order_id: Optional[str] = None
    stop_price: Optional[float] = None
    post_only: bool = False
    reduce_only: bool = False
    fills: List[Dict] = field(default_factory=list)

    @property
    def remaining_quantity(self) -> float:
        return self.quantity - self.filled_quantity

    @property
    def is_complete(self) -> bool:
        return self.status in [OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED, OrderStatus.EXPIRED]


@dataclass
class Position:
    """Position tracking."""
    symbol: str
    side: OrderSide
    quantity: float
    entry_price: float
    current_price: float
    entry_time: datetime
    entry_zscore: float = 0.0
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    bars_held: int = 0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0
    max_favorable_excursion: float = 0.0
    max_adverse_excursion: float = 0.0
    scale_out_executed: bool = False

    @property
    def notional_value(self) -> float:
        return self.quantity * self.current_price

    @property
    def pnl_pct(self) -> float:
        if self.entry_price == 0:
            return 0.0
        if self.side == OrderSide.BUY:
            return (self.current_price - self.entry_price) / self.entry_price
        else:
            return (self.entry_price - self.current_price) / self.entry_price

    def update_price(self, price: float):
        """Update current price and track excursions."""
        self.current_price = price
        pnl = self.pnl_pct

        if pnl > self.max_favorable_excursion:
            self.max_favorable_excursion = pnl
        if pnl < -self.max_adverse_excursion:
            self.max_adverse_excursion = abs(pnl)

        # Calculate unrealized PnL
        if self.side == OrderSide.BUY:
            self.unrealized_pnl = (self.current_price - self.entry_price) * self.quantity
        else:
            self.unrealized_pnl = (self.entry_price - self.current_price) * self.quantity


@dataclass
class Trade:
    """Executed trade record."""
    id: str
    symbol: str
    side: OrderSide
    quantity: float
    price: float
    fee: float
    fee_currency: str
    timestamp: datetime
    order_id: str
    is_maker: bool = False
    pnl: float = 0.0


@dataclass
class PortfolioState:
    """Current portfolio state."""
    timestamp: datetime
    equity: float
    available_balance: float
    used_margin: float
    unrealized_pnl: float
    realized_pnl_today: float
    positions: Dict[str, Position] = field(default_factory=dict)
    daily_trades: int = 0
    consecutive_losses: int = 0
    peak_equity: float = 0.0

    @property
    def drawdown(self) -> float:
        if self.peak_equity == 0:
            return 0.0
        return (self.peak_equity - self.equity) / self.peak_equity


@dataclass
class RegimeState:
    """Current market regime state."""
    symbol: str
    timestamp: datetime
    adx: float
    hurst: float
    atr: float
    atr_ratio: float
    spread: float
    depth: float
    regime_type: RegimeType
    trading_allowed: bool
    reason: str = ""
    checks_passed: int = 0

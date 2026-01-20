"""
Portfolio management and position tracking.
"""
import logging
from typing import Dict, Optional, List
from datetime import datetime, timezone
from dataclasses import dataclass, field

from .events import (
    Position, Order, OrderSide, Trade, PortfolioState
)

logger = logging.getLogger(__name__)


@dataclass
class TradeRecord:
    """Complete record of a round-trip trade."""
    id: str
    symbol: str
    side: OrderSide
    entry_time: datetime
    entry_price: float
    entry_quantity: float
    exit_time: datetime = None
    exit_price: float = 0.0
    exit_quantity: float = 0.0
    realized_pnl: float = 0.0
    fees: float = 0.0
    holding_bars: int = 0
    exit_reason: str = ""
    max_favorable: float = 0.0
    max_adverse: float = 0.0


class Portfolio:
    """
    Portfolio management for tracking positions, PnL, and balances.
    """

    def __init__(self, config: Dict, initial_balance: float = 1000.0):
        self.config = config
        self.initial_balance = initial_balance

        # Balances
        self._balances: Dict[str, float] = {'USDT': initial_balance}

        # Positions
        self._positions: Dict[str, Position] = {}

        # Trade history
        self._trades: List[TradeRecord] = []
        self._pending_trades: Dict[str, TradeRecord] = {}

        # Performance tracking
        self._peak_equity = initial_balance
        self._total_realized_pnl = 0.0
        self._total_fees = 0.0
        self._win_count = 0
        self._loss_count = 0

    @property
    def equity(self) -> float:
        """Calculate total equity (balance + unrealized PnL)."""
        total = self._balances.get('USDT', 0)

        for pos in self._positions.values():
            total += pos.unrealized_pnl

        return total

    @property
    def available_balance(self) -> float:
        """Get available USDT balance."""
        return self._balances.get('USDT', 0)

    def get_state(self) -> PortfolioState:
        """Get current portfolio state snapshot."""
        return PortfolioState(
            timestamp=datetime.now(timezone.utc),
            equity=self.equity,
            available_balance=self.available_balance,
            used_margin=sum(p.notional_value for p in self._positions.values()),
            unrealized_pnl=sum(p.unrealized_pnl for p in self._positions.values()),
            realized_pnl_today=self._get_today_pnl(),
            positions=self._positions.copy(),
            daily_trades=self._get_today_trade_count(),
            consecutive_losses=self._get_consecutive_losses(),
            peak_equity=self._peak_equity
        )

    def update_balance(self, currency: str, amount: float):
        """Update balance for a currency."""
        self._balances[currency] = amount

    def sync_balances(self, balances: Dict[str, float]):
        """Sync balances from exchange."""
        self._balances = balances.copy()
        logger.debug(f"Balances synced: {balances}")

    def open_position(
        self,
        order: Order,
        entry_zscore: float = 0.0,
        stop_loss: float = None
    ) -> Position:
        """
        Open a new position from a filled order.

        Args:
            order: Filled entry order
            entry_zscore: Z-score at entry
            stop_loss: Stop loss price

        Returns:
            New Position object
        """
        position = Position(
            symbol=order.symbol,
            side=order.side,
            quantity=order.filled_quantity,
            entry_price=order.average_price,
            current_price=order.average_price,
            entry_time=datetime.now(timezone.utc),
            entry_zscore=entry_zscore,
            stop_loss=stop_loss
        )

        self._positions[order.symbol] = position

        # Create pending trade record
        trade_record = TradeRecord(
            id=f"trade_{order.id}",
            symbol=order.symbol,
            side=order.side,
            entry_time=datetime.now(timezone.utc),
            entry_price=order.average_price,
            entry_quantity=order.filled_quantity
        )
        self._pending_trades[order.symbol] = trade_record

        # Update USDT balance
        if order.side == OrderSide.BUY:
            cost = order.filled_quantity * order.average_price
            self._balances['USDT'] -= cost

        logger.info(f"Position opened: {order.side.value} {order.filled_quantity} {order.symbol} "
                   f"@ {order.average_price:.2f}")

        return position

    def close_position(
        self,
        symbol: str,
        exit_order: Order,
        exit_reason: str = ""
    ) -> Optional[TradeRecord]:
        """
        Close an existing position.

        Args:
            symbol: Position symbol
            exit_order: Filled exit order
            exit_reason: Reason for exit

        Returns:
            Completed TradeRecord
        """
        position = self._positions.get(symbol)
        if not position:
            logger.warning(f"No position to close for {symbol}")
            return None

        # Calculate PnL
        if position.side == OrderSide.BUY:
            pnl = (exit_order.average_price - position.entry_price) * position.quantity
        else:
            pnl = (position.entry_price - exit_order.average_price) * position.quantity

        # Update balances
        proceeds = exit_order.filled_quantity * exit_order.average_price
        self._balances['USDT'] += proceeds

        # Complete trade record
        trade_record = self._pending_trades.get(symbol)
        if trade_record:
            trade_record.exit_time = datetime.now(timezone.utc)
            trade_record.exit_price = exit_order.average_price
            trade_record.exit_quantity = exit_order.filled_quantity
            trade_record.realized_pnl = pnl
            trade_record.exit_reason = exit_reason
            trade_record.max_favorable = position.max_favorable_excursion
            trade_record.max_adverse = position.max_adverse_excursion
            trade_record.holding_bars = position.bars_held

            self._trades.append(trade_record)
            del self._pending_trades[symbol]

        # Update statistics
        self._total_realized_pnl += pnl
        if pnl >= 0:
            self._win_count += 1
        else:
            self._loss_count += 1

        # Update peak equity
        if self.equity > self._peak_equity:
            self._peak_equity = self.equity

        # Remove position
        del self._positions[symbol]

        logger.info(f"Position closed: {symbol} @ {exit_order.average_price:.2f}, "
                   f"PnL: {pnl:+.2f} ({exit_reason})")

        return trade_record

    def update_position_price(self, symbol: str, current_price: float):
        """Update current price for a position."""
        if symbol in self._positions:
            self._positions[symbol].update_price(current_price)

    def update_position_bars(self, symbol: str):
        """Increment bars held for a position."""
        if symbol in self._positions:
            self._positions[symbol].bars_held += 1

    def scale_out_position(
        self,
        symbol: str,
        exit_order: Order,
        scale_pct: float = 0.5
    ) -> float:
        """
        Scale out of a position (partial close).

        Args:
            symbol: Position symbol
            exit_order: Filled partial exit order
            scale_pct: Percentage closed

        Returns:
            Realized PnL from the scale-out
        """
        position = self._positions.get(symbol)
        if not position:
            return 0.0

        closed_qty = exit_order.filled_quantity

        # Calculate PnL for closed portion
        if position.side == OrderSide.BUY:
            pnl = (exit_order.average_price - position.entry_price) * closed_qty
        else:
            pnl = (position.entry_price - exit_order.average_price) * closed_qty

        # Update balances
        proceeds = closed_qty * exit_order.average_price
        self._balances['USDT'] += proceeds

        # Update position quantity
        position.quantity -= closed_qty
        position.realized_pnl += pnl
        position.scale_out_executed = True

        self._total_realized_pnl += pnl

        logger.info(f"Scaled out {scale_pct*100:.0f}% of {symbol}: "
                   f"PnL: {pnl:+.2f}, remaining: {position.quantity}")

        return pnl

    def get_position(self, symbol: str) -> Optional[Position]:
        """Get position for a symbol."""
        return self._positions.get(symbol)

    def get_all_positions(self) -> Dict[str, Position]:
        """Get all open positions."""
        return self._positions.copy()

    def has_position(self, symbol: str) -> bool:
        """Check if position exists for symbol."""
        return symbol in self._positions

    def get_trades(self, limit: int = 100) -> List[TradeRecord]:
        """Get recent completed trades."""
        return self._trades[-limit:]

    def get_statistics(self) -> Dict:
        """Get portfolio statistics."""
        total_trades = self._win_count + self._loss_count
        win_rate = self._win_count / total_trades if total_trades > 0 else 0

        # Calculate profit factor
        gross_profit = sum(t.realized_pnl for t in self._trades if t.realized_pnl > 0)
        gross_loss = abs(sum(t.realized_pnl for t in self._trades if t.realized_pnl < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')

        # Calculate average win/loss
        wins = [t.realized_pnl for t in self._trades if t.realized_pnl > 0]
        losses = [t.realized_pnl for t in self._trades if t.realized_pnl < 0]
        avg_win = sum(wins) / len(wins) if wins else 0
        avg_loss = sum(losses) / len(losses) if losses else 0

        # Calculate expectancy
        expectancy = (win_rate * avg_win) + ((1 - win_rate) * avg_loss)

        # Calculate drawdown
        drawdown = (self._peak_equity - self.equity) / self._peak_equity if self._peak_equity > 0 else 0

        return {
            'initial_balance': self.initial_balance,
            'current_equity': self.equity,
            'total_return': (self.equity - self.initial_balance) / self.initial_balance,
            'realized_pnl': self._total_realized_pnl,
            'unrealized_pnl': sum(p.unrealized_pnl for p in self._positions.values()),
            'total_trades': total_trades,
            'wins': self._win_count,
            'losses': self._loss_count,
            'win_rate': win_rate,
            'profit_factor': profit_factor,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'expectancy': expectancy,
            'peak_equity': self._peak_equity,
            'current_drawdown': drawdown,
            'open_positions': len(self._positions),
            'total_fees': self._total_fees
        }

    def _get_today_pnl(self) -> float:
        """Get realized PnL for today."""
        today = datetime.now(timezone.utc).date()
        return sum(
            t.realized_pnl for t in self._trades
            if t.exit_time and t.exit_time.date() == today
        )

    def _get_today_trade_count(self) -> int:
        """Get number of trades completed today."""
        today = datetime.now(timezone.utc).date()
        return sum(
            1 for t in self._trades
            if t.exit_time and t.exit_time.date() == today
        )

    def _get_consecutive_losses(self) -> int:
        """Get current consecutive losing streak."""
        consecutive = 0
        for trade in reversed(self._trades):
            if trade.realized_pnl < 0:
                consecutive += 1
            else:
                break
        return consecutive

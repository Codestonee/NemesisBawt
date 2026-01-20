"""
Risk manager implementing position sizing and portfolio risk controls.
"""
import logging
from typing import Dict, Optional, Tuple, List
from datetime import datetime, date
from dataclasses import dataclass

from .events import Signal, SignalType, OrderSide, Position, PortfolioState

logger = logging.getLogger(__name__)


@dataclass
class RiskCheckResult:
    """Result of a risk check."""
    allowed: bool
    reason: str
    adjusted_size: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0


class RiskManager:
    """
    Portfolio and position risk management.

    Implements:
    - Fixed fractional position sizing
    - Volatility-adjusted sizing
    - Daily loss limits
    - Max drawdown protection
    - Position limits
    """

    def __init__(self, config: Dict):
        self.config = config
        self.risk_config = config.get('risk', {})

        # Risk parameters
        self.risk_per_trade = self.risk_config.get('risk_per_trade', 0.01)  # 1%
        self.max_daily_loss = self.risk_config.get('max_daily_loss', 0.05)  # 5%
        self.max_drawdown = self.risk_config.get('max_drawdown', 0.15)  # 15%
        self.max_positions = self.risk_config.get('max_positions', 2)
        self.max_position_pct = self.risk_config.get('max_position_pct', 0.5)  # 50%
        self.stop_atr_multiplier = self.risk_config.get('stop_atr_multiplier', 1.5)
        self.max_consecutive_losses = self.risk_config.get('max_consecutive_losses', 5)

        # State tracking
        self._daily_pnl = 0.0
        self._daily_trades = 0
        self._consecutive_losses = 0
        self._peak_equity = 0.0
        self._current_date = date.today()
        self._positions: Dict[str, Position] = {}

        # Circuit breakers
        self._circuit_breakers: Dict[str, datetime] = {}

    def check_trade(
        self,
        signal: Signal,
        portfolio: PortfolioState,
        atr: float
    ) -> RiskCheckResult:
        """
        Check if trade should be allowed and calculate position size.

        Args:
            signal: Trading signal
            portfolio: Current portfolio state
            atr: Current ATR for the symbol

        Returns:
            RiskCheckResult with sizing and stop levels
        """
        # Reset daily counters if new day
        self._check_daily_reset()

        # Update peak equity
        if portfolio.equity > self._peak_equity:
            self._peak_equity = portfolio.equity

        # Check 1: Daily loss limit
        if self._daily_pnl < -self.max_daily_loss * portfolio.equity:
            return RiskCheckResult(
                allowed=False,
                reason=f"Daily loss limit reached ({self._daily_pnl:.2f})"
            )

        # Check 2: Max drawdown
        drawdown = (self._peak_equity - portfolio.equity) / self._peak_equity if self._peak_equity > 0 else 0
        if drawdown > self.max_drawdown:
            return RiskCheckResult(
                allowed=False,
                reason=f"Max drawdown reached ({drawdown*100:.1f}%)"
            )

        # Check 3: Max positions
        if len(self._positions) >= self.max_positions:
            return RiskCheckResult(
                allowed=False,
                reason=f"Max positions reached ({self.max_positions})"
            )

        # Check 4: Consecutive losses
        if self._consecutive_losses >= self.max_consecutive_losses:
            return RiskCheckResult(
                allowed=False,
                reason=f"Max consecutive losses reached ({self.max_consecutive_losses})"
            )

        # Check 5: Circuit breaker
        if signal.symbol in self._circuit_breakers:
            if datetime.utcnow() < self._circuit_breakers[signal.symbol]:
                return RiskCheckResult(
                    allowed=False,
                    reason="Circuit breaker active"
                )

        # Calculate position size
        position_size, stop_loss = self._calculate_position_size(
            signal, portfolio, atr
        )

        if position_size <= 0:
            return RiskCheckResult(
                allowed=False,
                reason="Position size too small"
            )

        # Calculate take profit (not used for mean reversion but available)
        take_profit = self._calculate_take_profit(signal, atr)

        return RiskCheckResult(
            allowed=True,
            reason="All checks passed",
            adjusted_size=position_size,
            stop_loss=stop_loss,
            take_profit=take_profit
        )

    def _calculate_position_size(
        self,
        signal: Signal,
        portfolio: PortfolioState,
        atr: float
    ) -> Tuple[float, float]:
        """
        Calculate position size using fixed fractional method with volatility adjustment.

        Args:
            signal: Trading signal
            portfolio: Current portfolio state
            atr: Current ATR

        Returns:
            Tuple of (position_size_in_base, stop_loss_price)
        """
        equity = portfolio.equity
        entry_price = signal.price

        # Calculate stop distance (ATR-based)
        stop_distance = atr * self.stop_atr_multiplier

        if signal.signal_type == SignalType.LONG:
            stop_price = entry_price - stop_distance
        else:
            stop_price = entry_price + stop_distance

        # Fixed fractional: risk amount = equity * risk_per_trade
        risk_amount = equity * self.risk_per_trade

        # Position size = risk_amount / stop_distance_pct
        stop_distance_pct = stop_distance / entry_price
        position_value = risk_amount / stop_distance_pct

        # Apply max position size limit
        max_position_value = equity * self.max_position_pct
        position_value = min(position_value, max_position_value)

        # Apply available balance limit
        position_value = min(position_value, portfolio.available_balance * 0.95)

        # Convert to base currency quantity
        position_size = position_value / entry_price

        # Check minimum notional (Binance requires $10 min)
        min_notional = self.config.get('exchange', {}).get('min_notional', 10)
        if position_value < min_notional:
            logger.warning(f"Position value ${position_value:.2f} below minimum ${min_notional}")
            return 0.0, stop_price

        return position_size, stop_price

    def _calculate_take_profit(self, signal: Signal, atr: float) -> float:
        """
        Calculate take profit level.

        For mean reversion, we target Z-score returning to 0,
        but also set an ATR-based TP as a backup.

        Args:
            signal: Trading signal
            atr: Current ATR

        Returns:
            Take profit price
        """
        entry_price = signal.price
        tp_distance = atr * 2.0  # 2x ATR for TP

        if signal.signal_type == SignalType.LONG:
            return entry_price + tp_distance
        else:
            return entry_price - tp_distance

    def record_trade_result(
        self,
        symbol: str,
        pnl: float,
        is_win: bool
    ):
        """
        Record a completed trade for risk tracking.

        Args:
            symbol: Trading pair symbol
            pnl: Realized PnL
            is_win: Whether trade was profitable
        """
        self._daily_pnl += pnl
        self._daily_trades += 1

        if is_win:
            self._consecutive_losses = 0
        else:
            self._consecutive_losses += 1

            # Activate circuit breaker if losing streak
            if self._consecutive_losses >= 3:
                from datetime import timedelta
                self._circuit_breakers[symbol] = datetime.utcnow() + timedelta(minutes=5)
                logger.warning(f"Circuit breaker activated for {symbol} after {self._consecutive_losses} losses")

        logger.info(f"Trade recorded: PnL={pnl:.2f}, Daily PnL={self._daily_pnl:.2f}, "
                   f"Consecutive losses={self._consecutive_losses}")

    def add_position(self, position: Position):
        """Track a new position."""
        self._positions[position.symbol] = position

    def remove_position(self, symbol: str):
        """Remove a closed position."""
        if symbol in self._positions:
            del self._positions[symbol]

    def get_position(self, symbol: str) -> Optional[Position]:
        """Get current position for a symbol."""
        return self._positions.get(symbol)

    def get_all_positions(self) -> Dict[str, Position]:
        """Get all current positions."""
        return self._positions.copy()

    def _check_daily_reset(self):
        """Reset daily counters at start of new day."""
        today = date.today()
        if today != self._current_date:
            logger.info(f"New trading day - resetting daily counters. "
                       f"Previous day PnL: {self._daily_pnl:.2f}")
            self._daily_pnl = 0.0
            self._daily_trades = 0
            self._current_date = today

    def get_risk_metrics(self, portfolio: PortfolioState) -> Dict:
        """
        Get current risk metrics for monitoring.

        Returns:
            Dict with all risk metrics
        """
        drawdown = 0.0
        if self._peak_equity > 0:
            drawdown = (self._peak_equity - portfolio.equity) / self._peak_equity

        return {
            'daily_pnl': self._daily_pnl,
            'daily_pnl_pct': self._daily_pnl / portfolio.equity if portfolio.equity > 0 else 0,
            'daily_trades': self._daily_trades,
            'consecutive_losses': self._consecutive_losses,
            'peak_equity': self._peak_equity,
            'current_drawdown': drawdown,
            'max_drawdown_allowed': self.max_drawdown,
            'daily_loss_limit': self.max_daily_loss,
            'positions_count': len(self._positions),
            'max_positions': self.max_positions,
            'circuit_breakers_active': list(self._circuit_breakers.keys())
        }

    def check_emergency_exit(self, portfolio: PortfolioState) -> Tuple[bool, str]:
        """
        Check if emergency exit is needed.

        Returns:
            Tuple of (should_exit, reason)
        """
        # Check drawdown
        if self._peak_equity > 0:
            drawdown = (self._peak_equity - portfolio.equity) / self._peak_equity
            if drawdown > self.max_drawdown:
                return True, f"Max drawdown exceeded: {drawdown*100:.1f}%"

        # Check daily loss
        if portfolio.equity > 0:
            daily_loss_pct = -self._daily_pnl / portfolio.equity
            if daily_loss_pct > self.max_daily_loss:
                return True, f"Daily loss limit exceeded: {daily_loss_pct*100:.1f}%"

        return False, ""

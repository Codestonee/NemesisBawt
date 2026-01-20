"""
Strategy engine implementing mean reversion signal generation.
"""
import logging
from typing import Dict, Optional, List
from datetime import datetime

from .events import (
    Signal, SignalType, RegimeType, OrderSide, Candle, OrderbookSnapshot
)
from .feature_engine import FeatureEngine

logger = logging.getLogger(__name__)


class MeanReversionStrategy:
    """
    Mean Reversion Strategy with multi-factor confirmation.

    Signal generation based on:
    1. Z-Score deviation from mean
    2. RSI extremes
    3. Bollinger Band touch
    4. Volume confirmation
    5. Orderbook imbalance
    6. Divergence detection
    """

    def __init__(self, config: Dict, feature_engine: FeatureEngine):
        self.config = config
        self.strategy_config = config.get('strategy', {})
        self.feature_engine = feature_engine

        # Strategy parameters
        self.entry_zscore = self.strategy_config.get('entry_zscore', 2.0)
        self.exit_zscore = self.strategy_config.get('exit_zscore', 0.3)
        self.rsi_oversold = self.strategy_config.get('rsi_oversold', 30)
        self.rsi_overbought = self.strategy_config.get('rsi_overbought', 70)
        self.confirmation_required = self.strategy_config.get('confirmation_required', 3)
        self.time_stop_bars = self.strategy_config.get('time_stop_bars', 30)

        # State tracking
        self._active_signals: Dict[str, Signal] = {}
        self._last_signal_time: Dict[str, datetime] = {}
        self._signal_cooldown_seconds = 60  # Minimum time between signals

    def update(self, symbol: str, candle: Candle, orderbook: Optional[OrderbookSnapshot] = None):
        """
        Update strategy with new market data.

        Args:
            symbol: Trading pair symbol
            candle: Latest candle data
            orderbook: Latest orderbook snapshot
        """
        # Update feature engine
        self.feature_engine.update_candle(candle)
        if orderbook:
            self.feature_engine.update_orderbook(orderbook)

    def generate_signal(self, symbol: str) -> Optional[Signal]:
        """
        Generate trading signal for a symbol.

        Args:
            symbol: Trading pair symbol

        Returns:
            Signal if conditions met, None otherwise
        """
        # Get features
        features = self.feature_engine.get_features(symbol)
        if features is None:
            return None

        # Check regime first
        regime = self.feature_engine.calculate_regime(symbol)
        if not regime.trading_allowed:
            logger.debug(f"Trading not allowed for {symbol}: {regime.reason}")
            return None

        # Check cooldown
        if symbol in self._last_signal_time:
            elapsed = (datetime.utcnow() - self._last_signal_time[symbol]).total_seconds()
            if elapsed < self._signal_cooldown_seconds:
                return None

        # Generate base signal from Z-score
        base_signal = self._zscore_signal(features)

        if base_signal == SignalType.HOLD:
            # Check for exit signal if we have an active position
            if symbol in self._active_signals:
                return self._check_exit_signal(symbol, features)
            return None

        # Calculate confirmations
        confirmations = self._calculate_confirmations(features, base_signal)

        if confirmations < self.confirmation_required:
            logger.debug(f"Signal for {symbol} has only {confirmations}/{self.confirmation_required} confirmations")
            return None

        # Create signal
        confidence = min(1.0, confirmations / 5.0)
        signal = Signal(
            symbol=symbol,
            signal_type=base_signal,
            timestamp=datetime.utcnow(),
            price=features['close'],
            zscore=features['zscore'],
            rsi=features['rsi'],
            confirmations=confirmations,
            regime=regime.regime_type,
            confidence=confidence,
            reason=self._build_signal_reason(features, base_signal, confirmations),
            metadata={
                'adx': features['adx'],
                'hurst': regime.hurst,
                'atr': features['atr'],
                'volume_ratio': features['volume_ratio'],
                'bb_pct': features['bb_pct'],
                'orderbook_imbalance': features.get('orderbook_imbalance', 0)
            }
        )

        self._active_signals[symbol] = signal
        self._last_signal_time[symbol] = datetime.utcnow()

        logger.info(f"Signal generated: {signal.signal_type.value} {symbol} @ {signal.price:.2f} "
                   f"(Z={signal.zscore:.2f}, RSI={signal.rsi:.1f}, conf={confirmations})")

        return signal

    def _zscore_signal(self, features: Dict) -> SignalType:
        """
        Generate base signal from Z-score.

        Args:
            features: Feature dictionary

        Returns:
            SignalType (LONG, SHORT, EXIT, or HOLD)
        """
        zscore = features.get('zscore', 0)

        if zscore < -self.entry_zscore:
            return SignalType.LONG  # Price is extremely undervalued
        elif zscore > self.entry_zscore:
            return SignalType.SHORT  # Price is extremely overvalued
        elif abs(zscore) < self.exit_zscore:
            return SignalType.EXIT  # Price has returned to mean
        else:
            return SignalType.HOLD

    def _calculate_confirmations(self, features: Dict, signal: SignalType) -> int:
        """
        Calculate number of confirmations for a signal.

        5-point system:
        1. Volume confirmation (capitulation)
        2. RSI confirmation
        3. Divergence check
        4. Orderbook imbalance
        5. Anti-knife: Wait for reversal candle

        Args:
            features: Feature dictionary
            signal: Base signal type

        Returns:
            Number of confirmations (0-5)
        """
        confirmations = 0

        # 1. Volume Confirmation (>1.5x average)
        if features.get('volume_ratio', 1) > 1.5:
            confirmations += 1
            logger.debug(f"Volume confirmation: ratio={features['volume_ratio']:.2f}")

        # 2. RSI Confirmation
        rsi = features.get('rsi', 50)
        if signal == SignalType.LONG and rsi < 35:
            confirmations += 1
            logger.debug(f"RSI confirmation for LONG: RSI={rsi:.1f}")
        elif signal == SignalType.SHORT and rsi > 65:
            confirmations += 1
            logger.debug(f"RSI confirmation for SHORT: RSI={rsi:.1f}")

        # 3. Divergence Check
        divergence = features.get('divergence')
        if signal == SignalType.LONG and divergence == 'bullish':
            confirmations += 1
            logger.debug("Bullish divergence confirmed")
        elif signal == SignalType.SHORT and divergence == 'bearish':
            confirmations += 1
            logger.debug("Bearish divergence confirmed")

        # 4. Orderbook Imbalance
        obi = features.get('orderbook_imbalance', 0)
        if signal == SignalType.LONG and obi > 0.3:
            confirmations += 1
            logger.debug(f"Orderbook imbalance confirms LONG: OBI={obi:.2f}")
        elif signal == SignalType.SHORT and obi < -0.3:
            confirmations += 1
            logger.debug(f"Orderbook imbalance confirms SHORT: OBI={obi:.2f}")

        # 5. Anti-Knife: Reversal candle
        is_bullish = features.get('is_bullish_candle', False)
        if signal == SignalType.LONG and is_bullish:
            confirmations += 1
            logger.debug("Bullish reversal candle confirmed")
        elif signal == SignalType.SHORT and not is_bullish:
            confirmations += 1
            logger.debug("Bearish reversal candle confirmed")

        return confirmations

    def _check_exit_signal(self, symbol: str, features: Dict) -> Optional[Signal]:
        """
        Check if position should be exited.

        Exit conditions:
        1. Z-score returned to 0
        2. Time stop reached
        3. Regime changed

        Args:
            symbol: Trading pair symbol
            features: Feature dictionary

        Returns:
            Exit Signal if conditions met
        """
        active_signal = self._active_signals.get(symbol)
        if active_signal is None:
            return None

        zscore = features.get('zscore', 0)
        reason = None

        # Primary: Mean reversion complete
        if active_signal.signal_type == SignalType.LONG and zscore >= 0:
            reason = "Mean reached (Z >= 0)"
        elif active_signal.signal_type == SignalType.SHORT and zscore <= 0:
            reason = "Mean reached (Z <= 0)"

        # Scale-out at halfway
        if reason is None:
            entry_z = active_signal.zscore
            if active_signal.signal_type == SignalType.LONG and zscore >= entry_z / 2:
                return Signal(
                    symbol=symbol,
                    signal_type=SignalType.SCALE_OUT,
                    timestamp=datetime.utcnow(),
                    price=features['close'],
                    zscore=zscore,
                    rsi=features['rsi'],
                    confirmations=0,
                    regime=RegimeType.RANGING,
                    reason="Halfway target reached"
                )

        if reason:
            # Clear active signal
            del self._active_signals[symbol]

            return Signal(
                symbol=symbol,
                signal_type=SignalType.EXIT,
                timestamp=datetime.utcnow(),
                price=features['close'],
                zscore=zscore,
                rsi=features['rsi'],
                confirmations=0,
                regime=RegimeType.RANGING,
                reason=reason
            )

        return None

    def _build_signal_reason(self, features: Dict, signal: SignalType, confirmations: int) -> str:
        """Build human-readable signal reason."""
        parts = []

        if signal == SignalType.LONG:
            parts.append(f"Z-score={features['zscore']:.2f} (oversold)")
        else:
            parts.append(f"Z-score={features['zscore']:.2f} (overbought)")

        parts.append(f"RSI={features['rsi']:.1f}")
        parts.append(f"{confirmations}/5 confirmations")

        return ", ".join(parts)

    def check_time_stop(self, symbol: str, bars_held: int) -> bool:
        """
        Check if time stop should trigger.

        Args:
            symbol: Trading pair symbol
            bars_held: Number of bars position has been held

        Returns:
            True if time stop should trigger
        """
        return bars_held >= self.time_stop_bars

    def check_regime_stop(self, symbol: str) -> bool:
        """
        Check if regime has changed unfavorably.

        Args:
            symbol: Trading pair symbol

        Returns:
            True if regime stop should trigger
        """
        regime = self.feature_engine.get_regime(symbol)
        if regime is None:
            return False

        # Exit if regime becomes trending
        return regime.regime_type in [RegimeType.TRENDING_UP, RegimeType.TRENDING_DOWN]

    def clear_signal(self, symbol: str):
        """Clear active signal for a symbol."""
        if symbol in self._active_signals:
            del self._active_signals[symbol]

    def get_active_signal(self, symbol: str) -> Optional[Signal]:
        """Get active signal for a symbol."""
        return self._active_signals.get(symbol)

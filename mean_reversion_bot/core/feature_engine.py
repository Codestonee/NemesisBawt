"""
Feature engine for calculating all technical indicators.
"""
import pandas as pd
import numpy as np
import logging
from typing import Dict, List, Optional, Tuple
from datetime import datetime

from .events import Candle, OrderbookSnapshot, RegimeState, RegimeType
from ..utils.indicators import (
    calculate_zscore,
    calculate_rsi,
    calculate_bollinger_bands,
    calculate_atr,
    calculate_adx,
    calculate_hurst,
    calculate_volatility_regime,
    detect_divergence,
    calculate_orderbook_imbalance
)

logger = logging.getLogger(__name__)


class FeatureEngine:
    """
    Calculates all technical indicators needed for the strategy.
    Maintains rolling windows of data and computed features.
    """

    def __init__(self, config: Dict):
        self.config = config
        self.strategy_config = config.get('strategy', {})
        self.regime_config = config.get('regime_filter', {})

        # Feature storage per symbol
        self._dataframes: Dict[str, pd.DataFrame] = {}
        self._orderbooks: Dict[str, OrderbookSnapshot] = {}

        # Regime state
        self._regime_states: Dict[str, RegimeState] = {}

    def update_candle(self, candle: Candle):
        """
        Update with new candle data.

        Args:
            candle: New candle to add
        """
        symbol = candle.symbol
        df = self._dataframes.get(symbol)

        # Create new row
        new_row = {
            'timestamp': candle.timestamp,
            'open': candle.open,
            'high': candle.high,
            'low': candle.low,
            'close': candle.close,
            'volume': candle.volume
        }

        if df is None:
            df = pd.DataFrame([new_row])
            df.set_index('timestamp', inplace=True)
        else:
            # Check if we need to update existing row or add new
            ts = candle.timestamp
            if ts in df.index:
                # Update existing candle
                df.loc[ts] = [candle.open, candle.high, candle.low, candle.close, candle.volume]
            else:
                # Add new candle
                new_df = pd.DataFrame([new_row])
                new_df.set_index('timestamp', inplace=True)
                df = pd.concat([df, new_df])
                # Keep only last 500 candles
                df = df.tail(500)

        self._dataframes[symbol] = df
        self._calculate_indicators(symbol)

    def update_orderbook(self, orderbook: OrderbookSnapshot):
        """Update orderbook data."""
        self._orderbooks[orderbook.symbol] = orderbook

    def load_historical(self, symbol: str, candles: List[Candle]):
        """
        Load historical candles.

        Args:
            symbol: Trading pair symbol
            candles: List of historical candles
        """
        if not candles:
            return

        data = []
        for c in candles:
            data.append({
                'timestamp': c.timestamp,
                'open': c.open,
                'high': c.high,
                'low': c.low,
                'close': c.close,
                'volume': c.volume
            })

        df = pd.DataFrame(data)
        df.set_index('timestamp', inplace=True)
        df = df.sort_index()

        self._dataframes[symbol] = df
        self._calculate_indicators(symbol)

        logger.info(f"Loaded {len(candles)} historical candles for {symbol}")

    def _calculate_indicators(self, symbol: str):
        """Calculate all indicators for a symbol."""
        df = self._dataframes.get(symbol)
        if df is None or len(df) < 20:
            return

        try:
            # Z-Score
            lookback = self.strategy_config.get('lookback_period', 200)
            df['zscore'] = calculate_zscore(df['close'], min(lookback, len(df)))

            # RSI
            rsi_period = self.strategy_config.get('rsi_period', 14)
            df['rsi'] = calculate_rsi(df['close'], rsi_period)

            # Bollinger Bands
            bb_period = self.strategy_config.get('bb_period', 20)
            bb_std = self.strategy_config.get('bb_std', 2.0)
            df['bb_upper'], df['bb_middle'], df['bb_lower'] = calculate_bollinger_bands(
                df['close'], bb_period, bb_std
            )

            # ATR
            atr_period = self.regime_config.get('atr_period', 14)
            df['atr'] = calculate_atr(df['high'], df['low'], df['close'], atr_period)

            # ADX
            adx_period = self.regime_config.get('adx_period', 14)
            df['adx'], df['plus_di'], df['minus_di'] = calculate_adx(
                df['high'], df['low'], df['close'], adx_period
            )

            # Volume indicators
            df['volume_sma'] = df['volume'].rolling(window=20).mean()
            df['volume_ratio'] = df['volume'] / (df['volume_sma'] + 1e-9)

            # Store back
            self._dataframes[symbol] = df

        except Exception as e:
            logger.error(f"Error calculating indicators for {symbol}: {e}")

    def get_features(self, symbol: str) -> Optional[Dict]:
        """
        Get current features for a symbol.

        Returns:
            Dict with all current indicator values
        """
        df = self._dataframes.get(symbol)
        if df is None or len(df) < 50:
            return None

        try:
            latest = df.iloc[-1]
            orderbook = self._orderbooks.get(symbol)

            features = {
                'symbol': symbol,
                'timestamp': df.index[-1],
                'close': latest['close'],
                'open': latest['open'],
                'high': latest['high'],
                'low': latest['low'],
                'volume': latest['volume'],

                # Trend/Mean Reversion
                'zscore': latest.get('zscore', 0),
                'rsi': latest.get('rsi', 50),

                # Bollinger Bands
                'bb_upper': latest.get('bb_upper', 0),
                'bb_middle': latest.get('bb_middle', 0),
                'bb_lower': latest.get('bb_lower', 0),
                'bb_pct': self._calculate_bb_pct(latest),

                # Volatility
                'atr': latest.get('atr', 0),
                'atr_pct': latest.get('atr', 0) / latest['close'] if latest['close'] > 0 else 0,

                # Trend Strength
                'adx': latest.get('adx', 0),
                'plus_di': latest.get('plus_di', 0),
                'minus_di': latest.get('minus_di', 0),

                # Volume
                'volume_ratio': latest.get('volume_ratio', 1),
                'is_volume_spike': latest.get('volume_ratio', 1) > 1.5,

                # Hurst Exponent
                'hurst': self._calculate_hurst(symbol),

                # Recent price changes
                'price_change_1': self._calculate_price_change(df, 1),
                'price_change_5': self._calculate_price_change(df, 5),
                'price_change_10': self._calculate_price_change(df, 10),

                # Divergence
                'divergence': self._check_divergence(df),

                # Candle patterns
                'is_bullish_candle': latest['close'] > latest['open'],
                'candle_body_pct': abs(latest['close'] - latest['open']) / latest['close'],
            }

            # Orderbook features
            if orderbook:
                features.update({
                    'spread': orderbook.spread,
                    'orderbook_imbalance': orderbook.imbalance,
                    'bid_depth': orderbook.bid_volume,
                    'ask_depth': orderbook.ask_volume,
                    'mid_price': orderbook.mid_price
                })
            else:
                features.update({
                    'spread': 0.001,
                    'orderbook_imbalance': 0,
                    'bid_depth': 0,
                    'ask_depth': 0,
                    'mid_price': latest['close']
                })

            return features

        except Exception as e:
            logger.error(f"Error getting features for {symbol}: {e}")
            return None

    def _calculate_bb_pct(self, row) -> float:
        """Calculate Bollinger Band percentage position."""
        bb_range = row.get('bb_upper', 0) - row.get('bb_lower', 0)
        if bb_range <= 0:
            return 0.5
        return (row['close'] - row.get('bb_lower', 0)) / bb_range

    def _calculate_hurst(self, symbol: str) -> float:
        """Calculate Hurst exponent for a symbol."""
        df = self._dataframes.get(symbol)
        if df is None or len(df) < 100:
            return 0.5

        window = self.regime_config.get('hurst_window', 100)
        return calculate_hurst(df['close'].values, window)

    def _calculate_price_change(self, df: pd.DataFrame, periods: int) -> float:
        """Calculate price change over N periods."""
        if len(df) <= periods:
            return 0
        return (df['close'].iloc[-1] - df['close'].iloc[-periods-1]) / df['close'].iloc[-periods-1]

    def _check_divergence(self, df: pd.DataFrame) -> Optional[str]:
        """Check for RSI divergence."""
        if 'rsi' not in df.columns or len(df) < 6:
            return None
        return detect_divergence(df['close'], df['rsi'], lookback=5)

    def calculate_regime(self, symbol: str) -> RegimeState:
        """
        Calculate current market regime for a symbol.

        Returns:
            RegimeState with all regime indicators
        """
        features = self.get_features(symbol)
        if features is None:
            return RegimeState(
                symbol=symbol,
                timestamp=datetime.utcnow(),
                adx=0, hurst=0.5, atr=0, atr_ratio=1.0,
                spread=0.001, depth=0,
                regime_type=RegimeType.UNKNOWN,
                trading_allowed=False,
                reason="Insufficient data"
            )

        # Get thresholds from config
        adx_threshold = self.regime_config.get('adx_threshold', 25)
        adx_halt = self.regime_config.get('adx_halt_threshold', 35)
        hurst_threshold = self.regime_config.get('hurst_threshold', 0.5)
        hurst_halt = self.regime_config.get('hurst_halt_threshold', 0.6)
        atr_low = self.regime_config.get('atr_low_ratio', 0.8)
        atr_high = self.regime_config.get('atr_high_ratio', 1.5)
        atr_halt = self.regime_config.get('atr_halt_ratio', 2.0)
        min_spread = self.regime_config.get('min_spread', 0.0015)
        min_depth = self.regime_config.get('min_depth_usd', 50000)

        # Calculate ATR ratio
        df = self._dataframes.get(symbol)
        atr_ratio = 1.0
        if df is not None and 'atr' in df.columns:
            atr_avg = df['atr'].rolling(30 * 288).mean().iloc[-1] if len(df) > 30 * 288 else df['atr'].mean()
            atr_ratio = features['atr'] / (atr_avg + 1e-9)

        # Run checks
        checks_passed = 0
        reasons = []

        # Check 1: ADX (trend strength)
        if features['adx'] < adx_threshold:
            checks_passed += 1
        else:
            reasons.append(f"ADX={features['adx']:.1f} > {adx_threshold}")

        # Check 2: Hurst (mean reversion probability)
        if features['hurst'] < hurst_threshold:
            checks_passed += 1
        else:
            reasons.append(f"Hurst={features['hurst']:.2f} > {hurst_threshold}")

        # Check 3: Volatility regime
        if atr_low < atr_ratio < atr_high:
            checks_passed += 1
        else:
            reasons.append(f"ATR ratio={atr_ratio:.2f} outside [{atr_low}, {atr_high}]")

        # Check 4: Liquidity
        spread = features.get('spread', 0.001)
        depth = features.get('bid_depth', 0) + features.get('ask_depth', 0)
        if spread < min_spread:
            checks_passed += 1
        else:
            reasons.append(f"Spread={spread*100:.3f}% > {min_spread*100:.3f}%")

        # Determine regime type
        if features['adx'] > adx_halt:
            if features['plus_di'] > features['minus_di']:
                regime_type = RegimeType.TRENDING_UP
            else:
                regime_type = RegimeType.TRENDING_DOWN
        elif atr_ratio > atr_halt:
            regime_type = RegimeType.HIGH_VOLATILITY
        elif atr_ratio < 0.5:
            regime_type = RegimeType.LOW_VOLATILITY
        else:
            regime_type = RegimeType.RANGING

        # Trading allowed if 3+ checks pass and no halt conditions
        trading_allowed = (
            checks_passed >= 3 and
            features['adx'] < adx_halt and
            features['hurst'] < hurst_halt and
            atr_ratio < atr_halt
        )

        regime_state = RegimeState(
            symbol=symbol,
            timestamp=datetime.utcnow(),
            adx=features['adx'],
            hurst=features['hurst'],
            atr=features['atr'],
            atr_ratio=atr_ratio,
            spread=spread,
            depth=depth,
            regime_type=regime_type,
            trading_allowed=trading_allowed,
            reason='; '.join(reasons) if reasons else "All checks passed",
            checks_passed=checks_passed
        )

        self._regime_states[symbol] = regime_state
        return regime_state

    def get_regime(self, symbol: str) -> Optional[RegimeState]:
        """Get current regime state for a symbol."""
        return self._regime_states.get(symbol)

    def get_dataframe(self, symbol: str) -> Optional[pd.DataFrame]:
        """Get the full dataframe for a symbol."""
        return self._dataframes.get(symbol)

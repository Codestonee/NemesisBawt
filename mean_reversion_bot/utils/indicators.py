"""
Technical indicators for mean reversion strategy.
Implements Z-Score, RSI, Bollinger Bands, ATR, ADX, and Hurst Exponent.
"""
import numpy as np
import pandas as pd
from typing import Tuple, Optional
import logging

logger = logging.getLogger(__name__)


def calculate_zscore(close: pd.Series, period: int = 200) -> pd.Series:
    """
    Calculate Z-Score: standard deviations from mean.

    Args:
        close: Close price series
        period: Lookback period

    Returns:
        Z-score series
    """
    sma = close.rolling(window=period).mean()
    std = close.rolling(window=period).std()
    zscore = (close - sma) / (std + 1e-9)  # Avoid division by zero
    return zscore


def calculate_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """
    Calculate Relative Strength Index.

    Args:
        close: Close price series
        period: RSI period

    Returns:
        RSI series (0-100)
    """
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)

    avg_gain = gain.rolling(window=period).mean()
    avg_loss = loss.rolling(window=period).mean()

    rs = avg_gain / (avg_loss + 1e-9)
    rsi = 100 - (100 / (1 + rs))

    return rsi


def calculate_bollinger_bands(
    close: pd.Series,
    period: int = 20,
    std_dev: float = 2.0
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """
    Calculate Bollinger Bands.

    Args:
        close: Close price series
        period: Moving average period
        std_dev: Standard deviation multiplier

    Returns:
        Tuple of (upper_band, middle_band, lower_band)
    """
    middle = close.rolling(window=period).mean()
    std = close.rolling(window=period).std()

    upper = middle + (std * std_dev)
    lower = middle - (std * std_dev)

    return upper, middle, lower


def calculate_atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14
) -> pd.Series:
    """
    Calculate Average True Range.

    Args:
        high: High price series
        low: Low price series
        close: Close price series
        period: ATR period

    Returns:
        ATR series
    """
    prev_close = close.shift(1)

    tr1 = high - low
    tr2 = abs(high - prev_close)
    tr3 = abs(low - prev_close)

    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    atr = tr.rolling(window=period).mean()

    return atr


def calculate_adx(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """
    Calculate Average Directional Index (ADX).

    ADX < 25: Ranging market (good for mean reversion)
    ADX 25-35: Transitional
    ADX > 35: Strong trend (avoid mean reversion)

    Args:
        high: High price series
        low: Low price series
        close: Close price series
        period: ADX period

    Returns:
        Tuple of (adx, plus_di, minus_di)
    """
    # True Range
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = abs(high - prev_close)
    tr3 = abs(low - prev_close)
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    # Directional Movement
    up_move = high - high.shift(1)
    down_move = low.shift(1) - low

    # Plus DM: When up move is positive and greater than down move
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    # Minus DM: When down move is positive and greater than up move
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)

    # Smoothed values
    atr = tr.rolling(window=period).mean()
    plus_dm_smooth = plus_dm.rolling(window=period).mean()
    minus_dm_smooth = minus_dm.rolling(window=period).mean()

    # Directional Indicators
    plus_di = 100 * (plus_dm_smooth / (atr + 1e-9))
    minus_di = 100 * (minus_dm_smooth / (atr + 1e-9))

    # DX and ADX
    di_sum = plus_di + minus_di
    di_diff = abs(plus_di - minus_di)
    dx = 100 * (di_diff / (di_sum + 1e-9))
    adx = dx.rolling(window=period).mean()

    return adx, plus_di, minus_di


def calculate_hurst(price_series: pd.Series, window: int = 100) -> float:
    """
    Calculate Hurst Exponent using R/S analysis.

    H < 0.5: Anti-persistent (mean-reverting) - GOOD for mean reversion
    H = 0.5: Random walk
    H > 0.5: Persistent (trending) - BAD for mean reversion

    Args:
        price_series: Price series (minimum 'window' data points)
        window: Window size for calculation

    Returns:
        Hurst exponent value
    """
    if len(price_series) < window:
        return 0.5  # Default to random walk if insufficient data

    # Use returns instead of prices
    returns = np.diff(np.log(price_series[-window:]))

    if len(returns) < 20:
        return 0.5

    # Use multiple lag values for more robust estimation
    lags = range(2, min(window // 4, 20))
    tau = []

    for lag in lags:
        if lag >= len(returns):
            continue
        # Standard deviation of lagged differences
        std_lag = np.std(returns[lag:] - returns[:-lag])
        if std_lag > 0:
            tau.append(std_lag)
        else:
            tau.append(1e-9)

    if len(tau) < 5:
        return 0.5

    # Fit power law: tau ~ lag^H
    try:
        log_lags = np.log(list(lags)[:len(tau)])
        log_tau = np.log(tau)
        poly = np.polyfit(log_lags, log_tau, 1)
        hurst = poly[0]
        # Clamp to reasonable range
        return max(0.0, min(1.0, hurst))
    except Exception as e:
        logger.warning(f"Hurst calculation failed: {e}")
        return 0.5


def calculate_volatility_regime(
    atr: pd.Series,
    lookback_days: int = 30,
    bars_per_day: int = 288  # 5-minute bars
) -> Tuple[float, str]:
    """
    Determine volatility regime based on ATR ratio.

    Args:
        atr: ATR series
        lookback_days: Days to calculate average
        bars_per_day: Number of bars per day

    Returns:
        Tuple of (atr_ratio, regime_name)
    """
    lookback_bars = lookback_days * bars_per_day

    if len(atr) < lookback_bars:
        atr_avg = atr.mean()
    else:
        atr_avg = atr.iloc[-lookback_bars:].mean()

    current_atr = atr.iloc[-1]
    ratio = current_atr / (atr_avg + 1e-9)

    if ratio < 0.5:
        regime = "TOO_LOW"
    elif ratio < 0.8:
        regime = "LOW"
    elif ratio < 1.5:
        regime = "NORMAL"
    elif ratio < 2.0:
        regime = "HIGH"
    else:
        regime = "EXTREME"

    return ratio, regime


def detect_divergence(
    price: pd.Series,
    indicator: pd.Series,
    lookback: int = 5
) -> Optional[str]:
    """
    Detect bullish or bearish divergence.

    Bullish: Price makes lower low, indicator makes higher low
    Bearish: Price makes higher high, indicator makes lower high

    Args:
        price: Price series
        indicator: Indicator series (e.g., RSI)
        lookback: Lookback period for comparison

    Returns:
        'bullish', 'bearish', or None
    """
    if len(price) < lookback + 1 or len(indicator) < lookback + 1:
        return None

    current_price = price.iloc[-1]
    prev_price = price.iloc[-lookback]
    current_ind = indicator.iloc[-1]
    prev_ind = indicator.iloc[-lookback]

    # Bullish divergence: price lower low, indicator higher low
    if current_price < prev_price and current_ind > prev_ind:
        return "bullish"

    # Bearish divergence: price higher high, indicator lower high
    if current_price > prev_price and current_ind < prev_ind:
        return "bearish"

    return None


def calculate_orderbook_imbalance(
    bid_volume: float,
    ask_volume: float
) -> float:
    """
    Calculate orderbook imbalance.

    Positive: More buying pressure (bid-heavy)
    Negative: More selling pressure (ask-heavy)

    Args:
        bid_volume: Total bid volume
        ask_volume: Total ask volume

    Returns:
        Imbalance ratio (-1 to 1)
    """
    total = bid_volume + ask_volume
    if total == 0:
        return 0.0
    return (bid_volume - ask_volume) / total


def calculate_all_indicators(df: pd.DataFrame, config: dict) -> pd.DataFrame:
    """
    Calculate all technical indicators needed for the strategy.

    Args:
        df: DataFrame with OHLCV data
        config: Strategy configuration dict

    Returns:
        DataFrame with additional indicator columns
    """
    # Z-Score
    df['zscore'] = calculate_zscore(df['close'], config.get('lookback_period', 200))

    # RSI
    df['rsi'] = calculate_rsi(df['close'], config.get('rsi_period', 14))

    # Bollinger Bands
    bb_period = config.get('bb_period', 20)
    bb_std = config.get('bb_std', 2.0)
    df['bb_upper'], df['bb_middle'], df['bb_lower'] = calculate_bollinger_bands(
        df['close'], bb_period, bb_std
    )

    # ATR
    atr_period = config.get('atr_period', 14)
    df['atr'] = calculate_atr(df['high'], df['low'], df['close'], atr_period)

    # ADX
    adx_period = config.get('adx_period', 14)
    df['adx'], df['plus_di'], df['minus_di'] = calculate_adx(
        df['high'], df['low'], df['close'], adx_period
    )

    # Volume indicators
    df['volume_sma'] = df['volume'].rolling(window=20).mean()
    df['volume_ratio'] = df['volume'] / (df['volume_sma'] + 1e-9)

    return df

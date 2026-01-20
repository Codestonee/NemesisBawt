"""
Utility helper functions.
"""
import os
import yaml
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from dotenv import load_dotenv


def load_config(config_path: str = None) -> Dict[str, Any]:
    """
    Load configuration from YAML file with environment variable substitution.

    Args:
        config_path: Path to config.yaml file

    Returns:
        Configuration dictionary
    """
    if config_path is None:
        config_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            'config',
            'config.yaml'
        )

    # Load environment variables
    env_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
        '.env'
    )
    load_dotenv(env_path)

    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)

    # Substitute environment variables
    config = _substitute_env_vars(config)

    return config


def _substitute_env_vars(config: Any) -> Any:
    """Recursively substitute environment variables in config."""
    if isinstance(config, dict):
        return {k: _substitute_env_vars(v) for k, v in config.items()}
    elif isinstance(config, list):
        return [_substitute_env_vars(v) for v in config]
    elif isinstance(config, str) and config.startswith('${') and config.endswith('}'):
        env_var = config[2:-1]
        return os.getenv(env_var, '')
    return config


def setup_logging(
    level: str = 'INFO',
    log_file: str = None,
    console: bool = True
) -> logging.Logger:
    """
    Set up logging configuration.

    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR)
        log_file: Path to log file
        console: Whether to log to console

    Returns:
        Root logger
    """
    log_format = '%(asctime)s | %(levelname)-8s | %(name)-25s | %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'

    handlers = []

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(logging.Formatter(log_format, date_format))
        handlers.append(console_handler)

    if log_file:
        # Create logs directory if needed
        log_dir = os.path.dirname(log_file)
        if log_dir and not os.path.exists(log_dir):
            os.makedirs(log_dir)

        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(logging.Formatter(log_format, date_format))
        handlers.append(file_handler)

    logging.basicConfig(
        level=getattr(logging, level.upper()),
        handlers=handlers
    )

    return logging.getLogger()


def utc_now() -> datetime:
    """Get current UTC datetime."""
    return datetime.now(timezone.utc)


def timestamp_to_datetime(timestamp_ms: int) -> datetime:
    """Convert millisecond timestamp to datetime."""
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc)


def datetime_to_timestamp(dt: datetime) -> int:
    """Convert datetime to millisecond timestamp."""
    return int(dt.timestamp() * 1000)


def format_price(price: float, precision: int = 2) -> str:
    """Format price with appropriate precision."""
    if price >= 1000:
        return f"{price:,.{precision}f}"
    elif price >= 1:
        return f"{price:.{precision}f}"
    else:
        return f"{price:.8f}"


def format_quantity(quantity: float, precision: int = 6) -> str:
    """Format quantity with appropriate precision."""
    if quantity >= 1:
        return f"{quantity:.{precision}f}".rstrip('0').rstrip('.')
    else:
        return f"{quantity:.8f}".rstrip('0').rstrip('.')


def format_percent(value: float, precision: int = 2) -> str:
    """Format percentage value."""
    return f"{value * 100:.{precision}f}%"


def format_pnl(pnl: float, precision: int = 2) -> str:
    """Format PnL with sign and color hint."""
    sign = '+' if pnl >= 0 else ''
    return f"{sign}{pnl:.{precision}f}"


def round_to_tick(price: float, tick_size: float) -> float:
    """Round price to nearest tick size."""
    return round(price / tick_size) * tick_size


def round_to_lot(quantity: float, lot_size: float) -> float:
    """Round quantity to nearest lot size."""
    return round(quantity / lot_size) * lot_size


def calculate_fee(
    quantity: float,
    price: float,
    fee_rate: float,
    is_maker: bool = False
) -> float:
    """
    Calculate trading fee.

    Args:
        quantity: Trade quantity
        price: Trade price
        fee_rate: Fee rate (e.g., 0.001 for 0.1%)
        is_maker: Whether this is a maker order

    Returns:
        Fee amount in quote currency
    """
    notional = quantity * price
    return notional * fee_rate


def get_precision_from_tick(tick_size: float) -> int:
    """Get decimal precision from tick size."""
    if tick_size >= 1:
        return 0
    tick_str = f"{tick_size:.10f}"
    decimal_part = tick_str.split('.')[1]
    precision = len(decimal_part.rstrip('0'))
    return precision


class RateLimiter:
    """Simple rate limiter for API calls."""

    def __init__(self, max_calls: int, period_seconds: float):
        self.max_calls = max_calls
        self.period = period_seconds
        self.calls = []

    def can_call(self) -> bool:
        """Check if we can make another call."""
        now = utc_now().timestamp()
        # Remove old calls
        self.calls = [t for t in self.calls if now - t < self.period]
        return len(self.calls) < self.max_calls

    def record_call(self):
        """Record a call."""
        self.calls.append(utc_now().timestamp())

    async def wait_if_needed(self):
        """Wait if rate limit would be exceeded."""
        import asyncio
        while not self.can_call():
            await asyncio.sleep(0.1)
        self.record_call()


def generate_order_id(prefix: str = "MR") -> str:
    """Generate a unique order ID."""
    import uuid
    timestamp = datetime.utcnow().strftime('%Y%m%d%H%M%S')
    unique = str(uuid.uuid4())[:8]
    return f"{prefix}_{timestamp}_{unique}"

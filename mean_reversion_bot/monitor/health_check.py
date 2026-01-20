"""
Health monitoring and system status tracking.
"""
import asyncio
import logging
from typing import Dict, List, Optional
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, field
from enum import Enum

logger = logging.getLogger(__name__)


class ComponentStatus(Enum):
    """Component health status."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


@dataclass
class ComponentHealth:
    """Health status for a component."""
    name: str
    status: ComponentStatus
    last_check: datetime
    message: str = ""
    metrics: Dict = field(default_factory=dict)


class HealthMonitor:
    """
    System health monitoring.

    Tracks:
    - Exchange connectivity
    - WebSocket status
    - Data freshness
    - Order execution latency
    - Error rates
    """

    def __init__(self, config: Dict = None):
        self.config = config or {}

        # Component status
        self._components: Dict[str, ComponentHealth] = {}

        # Metrics
        self._order_latencies: List[float] = []
        self._error_counts: Dict[str, int] = {}
        self._last_candle_times: Dict[str, datetime] = {}
        self._last_orderbook_times: Dict[str, datetime] = {}

        # Thresholds
        self._data_stale_seconds = 60
        self._max_order_latency_ms = 5000
        self._error_rate_threshold = 0.1

        # Running state
        self._running = False
        self._check_interval = 30  # seconds

    async def start(self):
        """Start health monitoring."""
        self._running = True
        asyncio.create_task(self._monitor_loop())
        logger.info("Health monitor started")

    async def stop(self):
        """Stop health monitoring."""
        self._running = False
        logger.info("Health monitor stopped")

    async def _monitor_loop(self):
        """Main monitoring loop."""
        while self._running:
            try:
                await self._check_all_components()
                await asyncio.sleep(self._check_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health check error: {e}")
                await asyncio.sleep(5)

    async def _check_all_components(self):
        """Run all health checks."""
        now = datetime.now(timezone.utc)

        # Check data feed freshness
        for symbol, last_time in self._last_candle_times.items():
            age = (now - last_time).total_seconds()
            if age > self._data_stale_seconds:
                self._update_component(
                    f"data_feed_{symbol}",
                    ComponentStatus.UNHEALTHY,
                    f"Data stale: {age:.0f}s old"
                )
            else:
                self._update_component(
                    f"data_feed_{symbol}",
                    ComponentStatus.HEALTHY,
                    f"Data fresh: {age:.0f}s old"
                )

    def _update_component(
        self,
        name: str,
        status: ComponentStatus,
        message: str = "",
        metrics: Dict = None
    ):
        """Update component health status."""
        self._components[name] = ComponentHealth(
            name=name,
            status=status,
            last_check=datetime.now(timezone.utc),
            message=message,
            metrics=metrics or {}
        )

    # Data freshness tracking
    def record_candle(self, symbol: str):
        """Record candle received."""
        self._last_candle_times[symbol] = datetime.now(timezone.utc)

    def record_orderbook(self, symbol: str):
        """Record orderbook update received."""
        self._last_orderbook_times[symbol] = datetime.now(timezone.utc)

    # Order latency tracking
    def record_order_latency(self, latency_ms: float):
        """Record order execution latency."""
        self._order_latencies.append(latency_ms)
        # Keep last 100
        if len(self._order_latencies) > 100:
            self._order_latencies.pop(0)

    def get_avg_order_latency(self) -> float:
        """Get average order latency."""
        if not self._order_latencies:
            return 0
        return sum(self._order_latencies) / len(self._order_latencies)

    # Error tracking
    def record_error(self, error_type: str):
        """Record an error occurrence."""
        self._error_counts[error_type] = self._error_counts.get(error_type, 0) + 1

    def get_error_rate(self, error_type: str, window_minutes: int = 60) -> float:
        """Get error rate per minute."""
        count = self._error_counts.get(error_type, 0)
        return count / window_minutes

    # Component registration
    def set_exchange_status(self, connected: bool, message: str = ""):
        """Set exchange connection status."""
        status = ComponentStatus.HEALTHY if connected else ComponentStatus.UNHEALTHY
        self._update_component("exchange", status, message)

    def set_websocket_status(self, connected: bool, message: str = ""):
        """Set WebSocket connection status."""
        status = ComponentStatus.HEALTHY if connected else ComponentStatus.UNHEALTHY
        self._update_component("websocket", status, message)

    def set_database_status(self, connected: bool, message: str = ""):
        """Set database connection status."""
        status = ComponentStatus.HEALTHY if connected else ComponentStatus.UNHEALTHY
        self._update_component("database", status, message)

    # Status queries
    def get_status(self) -> Dict:
        """Get overall system status."""
        component_statuses = {
            name: {
                'status': comp.status.value,
                'message': comp.message,
                'last_check': comp.last_check.isoformat()
            }
            for name, comp in self._components.items()
        }

        # Determine overall health
        unhealthy = sum(1 for c in self._components.values()
                       if c.status == ComponentStatus.UNHEALTHY)
        degraded = sum(1 for c in self._components.values()
                      if c.status == ComponentStatus.DEGRADED)

        if unhealthy > 0:
            overall = ComponentStatus.UNHEALTHY
        elif degraded > 0:
            overall = ComponentStatus.DEGRADED
        else:
            overall = ComponentStatus.HEALTHY

        return {
            'overall': overall.value,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'components': component_statuses,
            'metrics': {
                'avg_order_latency_ms': self.get_avg_order_latency(),
                'error_counts': self._error_counts.copy(),
                'data_ages': {
                    symbol: (datetime.now(timezone.utc) - time).total_seconds()
                    for symbol, time in self._last_candle_times.items()
                }
            }
        }

    def is_healthy(self) -> bool:
        """Check if system is healthy enough to trade."""
        for comp in self._components.values():
            if comp.status == ComponentStatus.UNHEALTHY:
                return False
        return True

    def get_health_summary(self) -> str:
        """Get human-readable health summary."""
        status = self.get_status()

        lines = [
            f"System Status: {status['overall'].upper()}",
            f"Timestamp: {status['timestamp']}",
            "",
            "Components:"
        ]

        for name, comp in status['components'].items():
            icon = "✅" if comp['status'] == 'healthy' else "❌"
            lines.append(f"  {icon} {name}: {comp['status']} - {comp['message']}")

        lines.extend([
            "",
            "Metrics:",
            f"  Avg Order Latency: {status['metrics']['avg_order_latency_ms']:.0f}ms"
        ])

        for symbol, age in status['metrics']['data_ages'].items():
            lines.append(f"  {symbol} Data Age: {age:.0f}s")

        return "\n".join(lines)

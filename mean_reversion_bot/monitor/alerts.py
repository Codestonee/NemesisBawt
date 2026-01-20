"""
Alert system with Telegram notifications.
"""
import asyncio
import logging
import os
from typing import Optional, List
from datetime import datetime, timezone
from enum import Enum

logger = logging.getLogger(__name__)


class AlertLevel(Enum):
    """Alert severity levels."""
    INFO = "INFO"
    WARNING = "WARNING"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TelegramAlerts:
    """
    Telegram notification system for trade alerts and monitoring.
    """

    def __init__(
        self,
        bot_token: str = None,
        chat_id: str = None,
        enabled: bool = True
    ):
        self.bot_token = bot_token or os.getenv('TELEGRAM_BOT_TOKEN')
        self.chat_id = chat_id or os.getenv('TELEGRAM_CHAT_ID')
        self.enabled = enabled and self.bot_token and self.chat_id

        self._message_queue: asyncio.Queue = None
        self._running = False
        self._rate_limit_delay = 1.0  # Seconds between messages

        if self.enabled:
            logger.info("Telegram alerts enabled")
        else:
            logger.warning("Telegram alerts disabled (missing credentials)")

    async def start(self):
        """Start the alert system."""
        if not self.enabled:
            return

        self._message_queue = asyncio.Queue()
        self._running = True
        asyncio.create_task(self._process_queue())

    async def stop(self):
        """Stop the alert system."""
        self._running = False

    async def _process_queue(self):
        """Process queued messages with rate limiting."""
        import aiohttp

        while self._running:
            try:
                message = await asyncio.wait_for(
                    self._message_queue.get(),
                    timeout=1.0
                )

                await self._send_telegram(message)
                await asyncio.sleep(self._rate_limit_delay)

            except asyncio.TimeoutError:
                continue
            except Exception as e:
                logger.error(f"Error processing alert: {e}")

    async def _send_telegram(self, message: str):
        """Send message to Telegram."""
        import aiohttp

        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"

        payload = {
            'chat_id': self.chat_id,
            'text': message,
            'parse_mode': 'HTML'
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload) as resp:
                    if resp.status != 200:
                        error = await resp.text()
                        logger.error(f"Telegram API error: {error}")
        except Exception as e:
            logger.error(f"Failed to send Telegram message: {e}")

    def _queue_message(self, message: str):
        """Add message to queue."""
        if self.enabled and self._message_queue:
            try:
                self._message_queue.put_nowait(message)
            except asyncio.QueueFull:
                logger.warning("Alert queue full, dropping message")

    # Alert methods
    def trade_opened(
        self,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        zscore: float,
        stop_loss: float = None
    ):
        """Send trade opened alert."""
        emoji = "🟢" if side == "BUY" else "🔴"
        sl_text = f"\nStop Loss: ${stop_loss:.2f}" if stop_loss else ""

        message = f"""
{emoji} <b>Trade Opened</b>

Symbol: {symbol}
Side: {side}
Quantity: {quantity:.6f}
Entry: ${price:.2f}
Z-Score: {zscore:.2f}{sl_text}

⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(message.strip())

    def trade_closed(
        self,
        symbol: str,
        side: str,
        entry_price: float,
        exit_price: float,
        pnl: float,
        pnl_pct: float,
        reason: str
    ):
        """Send trade closed alert."""
        emoji = "💰" if pnl >= 0 else "💸"
        pnl_color = "green" if pnl >= 0 else "red"

        message = f"""
{emoji} <b>Trade Closed</b>

Symbol: {symbol}
Side: {side}
Entry: ${entry_price:.2f}
Exit: ${exit_price:.2f}

<b>PnL: ${pnl:+.2f} ({pnl_pct:+.2f}%)</b>
Reason: {reason}

⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(message.strip())

    def daily_summary(
        self,
        equity: float,
        daily_pnl: float,
        daily_pnl_pct: float,
        trades_count: int,
        win_rate: float
    ):
        """Send daily performance summary."""
        emoji = "📈" if daily_pnl >= 0 else "📉"

        message = f"""
{emoji} <b>Daily Summary</b>

Equity: ${equity:.2f}
Daily PnL: ${daily_pnl:+.2f} ({daily_pnl_pct:+.2f}%)
Trades: {trades_count}
Win Rate: {win_rate*100:.1f}%

⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d')}
"""
        self._queue_message(message.strip())

    def risk_alert(
        self,
        level: AlertLevel,
        title: str,
        message: str
    ):
        """Send risk management alert."""
        level_emoji = {
            AlertLevel.INFO: "ℹ️",
            AlertLevel.WARNING: "⚠️",
            AlertLevel.HIGH: "🚨",
            AlertLevel.CRITICAL: "🔴"
        }

        emoji = level_emoji.get(level, "⚠️")

        alert_message = f"""
{emoji} <b>Risk Alert - {level.value}</b>

<b>{title}</b>
{message}

⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(alert_message.strip())

    def system_alert(self, title: str, message: str, is_error: bool = False):
        """Send system status alert."""
        emoji = "❌" if is_error else "🤖"

        alert_message = f"""
{emoji} <b>{title}</b>

{message}

⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(alert_message.strip())

    def startup_message(self, mode: str, symbols: List[str], balance: float):
        """Send bot startup message."""
        message = f"""
🚀 <b>Mean Reversion Bot Started</b>

Mode: {mode}
Symbols: {', '.join(symbols)}
Balance: ${balance:.2f}

All systems operational!
⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(message.strip())

    def shutdown_message(self, reason: str = "Manual shutdown"):
        """Send bot shutdown message."""
        message = f"""
⏹️ <b>Bot Stopped</b>

Reason: {reason}
⏰ {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC
"""
        self._queue_message(message.strip())


class AlertManager:
    """
    Central alert manager coordinating multiple notification channels.
    """

    def __init__(self, config: Dict = None):
        self.config = config or {}
        self.telegram = TelegramAlerts(
            enabled=self.config.get('telegram_enabled', True)
        )

        # Alert history for deduplication
        self._recent_alerts: List[str] = []
        self._max_history = 100

    async def start(self):
        """Start alert manager."""
        await self.telegram.start()

    async def stop(self):
        """Stop alert manager."""
        await self.telegram.stop()

    def _should_send(self, alert_key: str) -> bool:
        """Check if alert should be sent (deduplication)."""
        if alert_key in self._recent_alerts:
            return False

        self._recent_alerts.append(alert_key)
        if len(self._recent_alerts) > self._max_history:
            self._recent_alerts.pop(0)

        return True

    def trade_alert(self, **kwargs):
        """Send trade alert."""
        action = kwargs.get('action', 'opened')
        if action == 'opened':
            self.telegram.trade_opened(**{k: v for k, v in kwargs.items() if k != 'action'})
        else:
            self.telegram.trade_closed(**{k: v for k, v in kwargs.items() if k != 'action'})

    def risk_alert(self, level: AlertLevel, title: str, message: str):
        """Send risk alert with deduplication."""
        alert_key = f"risk_{title}_{level.value}"
        if self._should_send(alert_key):
            self.telegram.risk_alert(level, title, message)

    def system_alert(self, title: str, message: str, is_error: bool = False):
        """Send system alert."""
        self.telegram.system_alert(title, message, is_error)

"""
Event bus for pub/sub communication between components.
"""
import asyncio
import logging
from typing import Callable, Dict, List, Any, Awaitable
from collections import defaultdict
from .events import Event, EventType

logger = logging.getLogger(__name__)


class EventBus:
    """
    Async event bus for decoupled communication.
    Supports both sync and async handlers.
    """

    def __init__(self):
        self._handlers: Dict[EventType, List[Callable]] = defaultdict(list)
        self._queue: asyncio.Queue = None
        self._running: bool = False
        self._task: asyncio.Task = None

    async def start(self):
        """Start the event bus processor."""
        if self._running:
            return

        self._queue = asyncio.Queue()
        self._running = True
        self._task = asyncio.create_task(self._process_events())
        logger.info("Event bus started")

    async def stop(self):
        """Stop the event bus processor."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Event bus stopped")

    def subscribe(self, event_type: EventType, handler: Callable):
        """
        Subscribe a handler to an event type.

        Args:
            event_type: The type of event to subscribe to
            handler: Callable that accepts an Event object
        """
        if handler not in self._handlers[event_type]:
            self._handlers[event_type].append(handler)
            logger.debug(f"Handler {handler.__name__} subscribed to {event_type.value}")

    def unsubscribe(self, event_type: EventType, handler: Callable):
        """
        Unsubscribe a handler from an event type.

        Args:
            event_type: The type of event to unsubscribe from
            handler: The handler to remove
        """
        if handler in self._handlers[event_type]:
            self._handlers[event_type].remove(handler)
            logger.debug(f"Handler {handler.__name__} unsubscribed from {event_type.value}")

    async def publish(self, event: Event):
        """
        Publish an event to all subscribers.

        Args:
            event: The event to publish
        """
        if self._queue is None:
            logger.warning("Event bus not started, processing event directly")
            await self._dispatch_event(event)
        else:
            await self._queue.put(event)

    def publish_sync(self, event: Event):
        """
        Publish an event synchronously (for use from sync code).

        Args:
            event: The event to publish
        """
        if self._queue is not None:
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.error("Event queue full, dropping event")

    async def _process_events(self):
        """Main event processing loop."""
        while self._running:
            try:
                event = await asyncio.wait_for(self._queue.get(), timeout=1.0)
                await self._dispatch_event(event)
                self._queue.task_done()
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error processing event: {e}", exc_info=True)

    async def _dispatch_event(self, event: Event):
        """
        Dispatch an event to all registered handlers.

        Args:
            event: The event to dispatch
        """
        handlers = self._handlers.get(event.event_type, [])

        if not handlers:
            logger.debug(f"No handlers for event type: {event.event_type.value}")
            return

        for handler in handlers:
            try:
                result = handler(event)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.error(f"Handler {handler.__name__} failed: {e}", exc_info=True)

    async def wait_for_event(
        self,
        event_type: EventType,
        timeout: float = None,
        predicate: Callable[[Event], bool] = None
    ) -> Event:
        """
        Wait for a specific event type.

        Args:
            event_type: The type of event to wait for
            timeout: Maximum time to wait (seconds)
            predicate: Optional filter function

        Returns:
            The matching event

        Raises:
            asyncio.TimeoutError: If timeout is reached
        """
        event_received = asyncio.Event()
        received_event = None

        async def waiter(event: Event):
            nonlocal received_event
            if predicate is None or predicate(event):
                received_event = event
                event_received.set()

        self.subscribe(event_type, waiter)

        try:
            await asyncio.wait_for(event_received.wait(), timeout=timeout)
            return received_event
        finally:
            self.unsubscribe(event_type, waiter)


# Global event bus instance
_event_bus: EventBus = None


def get_event_bus() -> EventBus:
    """Get the global event bus instance."""
    global _event_bus
    if _event_bus is None:
        _event_bus = EventBus()
    return _event_bus


def reset_event_bus():
    """Reset the global event bus (for testing)."""
    global _event_bus
    _event_bus = None

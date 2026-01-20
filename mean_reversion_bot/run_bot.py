"""
Main entry point for the Mean Reversion Bot.
Orchestrates all components and runs the trading loop.
"""
import asyncio
import signal
import sys
import os
import logging
from datetime import datetime, timezone
from typing import Optional

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.events import SignalType, OrderSide, Candle, Event, EventType
from core.event_bus import get_event_bus
from core.feature_engine import FeatureEngine
from core.strategy_engine import MeanReversionStrategy
from core.risk_manager import RiskManager
from core.execution_engine import ExecutionEngine
from core.portfolio import Portfolio
from core.persistence import Database
from exchange.exchange_api import ExchangeAPI
from exchange.data_feed import DataFeed
from monitor.alerts import AlertManager, AlertLevel
from monitor.health_check import HealthMonitor
from dashboard.server import DashboardServer
from utils.helpers import load_config, setup_logging

logger = logging.getLogger(__name__)


class MeanReversionBot:
    """
    Main bot class orchestrating all components.
    """

    def __init__(self, config_path: str = None):
        # Load configuration
        self.config = load_config(config_path)

        # Mode flags
        self.paper_trading = self.config.get('paper_trading', {}).get('enabled', True)
        self.testnet = self.config.get('exchange', {}).get('testnet', False)

        # Components
        self.exchange: ExchangeAPI = None
        self.data_feed: DataFeed = None
        self.feature_engine: FeatureEngine = None
        self.strategy: MeanReversionStrategy = None
        self.risk_manager: RiskManager = None
        self.execution_engine: ExecutionEngine = None
        self.portfolio: Portfolio = None
        self.database: Database = None
        self.alert_manager: AlertManager = None
        self.health_monitor: HealthMonitor = None
        self.dashboard: DashboardServer = None
        self.event_bus = get_event_bus()

        # Running state
        self._running = False
        self._symbols = []
        self._main_task: asyncio.Task = None

    async def initialize(self):
        """Initialize all bot components."""
        logger.info("=" * 60)
        logger.info("MEAN REVERSION BOT - Initializing")
        logger.info("=" * 60)

        # Get symbols from config
        primary_symbol = self.config.get('exchange', {}).get('symbol', 'BTCUSDT')
        secondary_symbols = self.config.get('exchange', {}).get('secondary_symbols', [])
        self._symbols = [primary_symbol] + secondary_symbols

        mode = "PAPER" if self.paper_trading else ("TESTNET" if self.testnet else "LIVE")
        logger.info(f"Mode: {mode}")
        logger.info(f"Symbols: {', '.join(self._symbols)}")

        # Initialize database
        self.database = Database()
        await self.database.connect()
        logger.info("Database connected")

        # Initialize exchange
        self.exchange = ExchangeAPI(
            exchange_name=self.config.get('exchange', {}).get('name', 'binance'),
            testnet=self.testnet,
            paper_trading=self.paper_trading
        )
        await self.exchange.connect()
        logger.info("Exchange connected")

        # Set initial paper trading balance
        if self.paper_trading:
            initial_balance = self.config.get('paper_trading', {}).get('initial_balance', 1000.0)
            self.exchange.set_paper_balance({'USDT': initial_balance})

        # Initialize portfolio
        balance = await self.exchange.fetch_balance()
        initial_equity = balance.get('USDT', 1000.0)
        self.portfolio = Portfolio(self.config, initial_balance=initial_equity)
        self.portfolio.sync_balances(balance)
        logger.info(f"Portfolio initialized with ${initial_equity:.2f}")

        # Initialize feature engine
        self.feature_engine = FeatureEngine(self.config)
        logger.info("Feature engine initialized")

        # Initialize strategy
        self.strategy = MeanReversionStrategy(self.config, self.feature_engine)
        logger.info("Strategy engine initialized")

        # Initialize risk manager
        self.risk_manager = RiskManager(self.config)
        logger.info("Risk manager initialized")

        # Initialize execution engine
        self.execution_engine = ExecutionEngine(self.exchange, self.config)
        await self.execution_engine.initialize()
        logger.info("Execution engine initialized")

        # Initialize data feed
        self.data_feed = DataFeed(
            exchange_api=self.exchange,
            symbols=self._symbols,
            timeframe=self.config.get('strategy', {}).get('timeframe', '5m'),
            testnet=self.testnet
        )

        # Register data callbacks
        self.data_feed.on_candle(self._on_candle)
        self.data_feed.on_orderbook(self._on_orderbook)

        logger.info("Data feed initialized")

        # Initialize monitoring
        self.alert_manager = AlertManager(self.config)
        await self.alert_manager.start()

        self.health_monitor = HealthMonitor(self.config)
        await self.health_monitor.start()

        logger.info("Monitoring initialized")

        # Initialize dashboard
        if self.config.get('dashboard', {}).get('enabled', True):
            self.dashboard = DashboardServer(
                host=self.config.get('dashboard', {}).get('host', '127.0.0.1'),
                port=self.config.get('dashboard', {}).get('port', 8080),
                bot_reference=self
            )
            self.dashboard.start()
            logger.info(f"Dashboard available at http://127.0.0.1:{self.config.get('dashboard', {}).get('port', 8080)}")

        # Start event bus
        await self.event_bus.start()

        # Load historical data
        await self._load_historical_data()

        logger.info("=" * 60)
        logger.info("Initialization complete!")
        logger.info("=" * 60)

    async def _load_historical_data(self):
        """Load historical candles for indicators."""
        for symbol in self._symbols:
            try:
                candles = await self.exchange.fetch_ohlcv(
                    symbol,
                    self.config.get('strategy', {}).get('timeframe', '5m'),
                    limit=300
                )
                self.feature_engine.load_historical(symbol, candles)
                logger.info(f"Loaded {len(candles)} historical candles for {symbol}")
            except Exception as e:
                logger.error(f"Failed to load historical data for {symbol}: {e}")

    async def run(self):
        """Run the main trading loop."""
        self._running = True

        # Send startup alert
        self.alert_manager.telegram.startup_message(
            mode="Paper Trading" if self.paper_trading else "Live Trading",
            symbols=self._symbols,
            balance=self.portfolio.equity
        )

        # Start data feed
        await self.data_feed.start()

        logger.info("Bot is now running. Press Ctrl+C to stop.")

        # Main loop
        try:
            while self._running:
                await self._main_loop_iteration()
                await asyncio.sleep(1)  # Main loop tick

        except asyncio.CancelledError:
            logger.info("Main loop cancelled")
        except Exception as e:
            logger.error(f"Main loop error: {e}", exc_info=True)
            self.alert_manager.system_alert("Error", str(e), is_error=True)
        finally:
            await self.shutdown()

    async def _main_loop_iteration(self):
        """Single iteration of the main loop."""
        try:
            # Update dashboard
            if self.dashboard:
                self._update_dashboard()

            # Check for emergency conditions
            portfolio_state = self.portfolio.get_state()
            should_exit, reason = self.risk_manager.check_emergency_exit(portfolio_state)

            if should_exit:
                logger.warning(f"Emergency exit triggered: {reason}")
                self.alert_manager.risk_alert(
                    AlertLevel.CRITICAL,
                    "Emergency Exit",
                    reason
                )
                await self._close_all_positions(reason)

            # Reconciliation (every 5 minutes)
            # This would be on a separate timer in production

        except Exception as e:
            logger.error(f"Main loop iteration error: {e}")

    async def _on_candle(self, candle: Candle, is_closed: bool):
        """Handle new candle data."""
        try:
            # Record for health monitoring
            self.health_monitor.record_candle(candle.symbol)

            # Update feature engine
            self.feature_engine.update_candle(candle)

            # Only process signals on closed candles
            if not is_closed:
                return

            # Update position bar counts
            if self.portfolio.has_position(candle.symbol):
                self.portfolio.update_position_bars(candle.symbol)
                self.portfolio.update_position_price(candle.symbol, candle.close)

            # Check for exit conditions on existing positions
            await self._check_exit_conditions(candle.symbol)

            # Generate new signals
            signal = self.strategy.generate_signal(candle.symbol)

            if signal and signal.signal_type in [SignalType.LONG, SignalType.SHORT]:
                await self._process_signal(signal)

        except Exception as e:
            logger.error(f"Error processing candle: {e}")
            self.health_monitor.record_error("candle_processing")

    async def _on_orderbook(self, orderbook):
        """Handle orderbook updates."""
        self.health_monitor.record_orderbook(orderbook.symbol)
        self.feature_engine.update_orderbook(orderbook)

    async def _process_signal(self, signal):
        """Process a trading signal."""
        symbol = signal.symbol

        # Skip if already in position
        if self.portfolio.has_position(symbol):
            logger.debug(f"Already have position in {symbol}, skipping signal")
            return

        # Get current features for ATR
        features = self.feature_engine.get_features(symbol)
        if not features:
            return

        # Risk check
        portfolio_state = self.portfolio.get_state()
        risk_result = self.risk_manager.check_trade(
            signal,
            portfolio_state,
            features['atr']
        )

        if not risk_result.allowed:
            logger.info(f"Trade rejected by risk manager: {risk_result.reason}")
            return

        # Execute trade
        order = await self.execution_engine.execute_signal(
            signal,
            risk_result.adjusted_size,
            risk_result.stop_loss
        )

        if order and order.status.value == 'FILLED':
            # Open position
            position = self.portfolio.open_position(
                order,
                entry_zscore=signal.zscore,
                stop_loss=risk_result.stop_loss
            )

            # Track in risk manager
            self.risk_manager.add_position(position)

            # Save to database
            await self.database.save_position({
                'symbol': position.symbol,
                'side': position.side.value,
                'quantity': position.quantity,
                'entry_price': position.entry_price,
                'current_price': position.current_price,
                'entry_time': position.entry_time.isoformat(),
                'entry_zscore': position.entry_zscore,
                'stop_loss': position.stop_loss
            })

            # Send alert
            self.alert_manager.trade_alert(
                action='opened',
                symbol=symbol,
                side=signal.signal_type.value,
                quantity=order.filled_quantity,
                price=order.average_price,
                zscore=signal.zscore,
                stop_loss=risk_result.stop_loss
            )

            logger.info(f"Position opened: {signal.signal_type.value} {order.filled_quantity} {symbol}")

    async def _check_exit_conditions(self, symbol: str):
        """Check if position should be exited."""
        position = self.portfolio.get_position(symbol)
        if not position:
            return

        features = self.feature_engine.get_features(symbol)
        if not features:
            return

        exit_reason = None

        # Check Z-score exit
        exit_signal = self.strategy._check_exit_signal(symbol, features)
        if exit_signal and exit_signal.signal_type == SignalType.EXIT:
            exit_reason = exit_signal.reason

        # Check time stop
        elif self.strategy.check_time_stop(symbol, position.bars_held):
            exit_reason = f"Time stop ({position.bars_held} bars)"

        # Check regime stop
        elif self.strategy.check_regime_stop(symbol):
            exit_reason = "Regime changed to trending"

        # Check stop loss
        elif position.stop_loss:
            if position.side == OrderSide.BUY and features['close'] <= position.stop_loss:
                exit_reason = "Stop loss hit"
            elif position.side == OrderSide.SELL and features['close'] >= position.stop_loss:
                exit_reason = "Stop loss hit"

        # Check scale-out
        if not exit_reason and not position.scale_out_executed:
            if exit_signal and exit_signal.signal_type == SignalType.SCALE_OUT:
                await self._scale_out_position(position)

        if exit_reason:
            await self._close_position(symbol, exit_reason)

    async def _close_position(self, symbol: str, reason: str):
        """Close a position."""
        position = self.portfolio.get_position(symbol)
        if not position:
            return

        # Execute close
        exit_order = await self.execution_engine.close_position(position, reason)

        if exit_order and exit_order.status.value == 'FILLED':
            # Close in portfolio
            trade_record = self.portfolio.close_position(symbol, exit_order, reason)

            # Remove from risk manager
            self.risk_manager.remove_position(symbol)

            # Record result
            is_win = trade_record.realized_pnl >= 0
            self.risk_manager.record_trade_result(symbol, trade_record.realized_pnl, is_win)

            # Clear strategy signal
            self.strategy.clear_signal(symbol)

            # Save to database
            await self.database.save_trade({
                'id': trade_record.id,
                'symbol': trade_record.symbol,
                'side': trade_record.side.value,
                'entry_time': trade_record.entry_time.isoformat(),
                'entry_price': trade_record.entry_price,
                'entry_quantity': trade_record.entry_quantity,
                'exit_time': trade_record.exit_time.isoformat() if trade_record.exit_time else None,
                'exit_price': trade_record.exit_price,
                'exit_quantity': trade_record.exit_quantity,
                'realized_pnl': trade_record.realized_pnl,
                'holding_bars': trade_record.holding_bars,
                'exit_reason': trade_record.exit_reason,
                'max_favorable': trade_record.max_favorable,
                'max_adverse': trade_record.max_adverse
            })

            await self.database.delete_position(symbol)

            # Send alert
            pnl_pct = (trade_record.exit_price - trade_record.entry_price) / trade_record.entry_price
            if trade_record.side == OrderSide.SELL:
                pnl_pct = -pnl_pct

            self.alert_manager.trade_alert(
                action='closed',
                symbol=symbol,
                side=trade_record.side.value,
                entry_price=trade_record.entry_price,
                exit_price=trade_record.exit_price,
                pnl=trade_record.realized_pnl,
                pnl_pct=pnl_pct * 100,
                reason=reason
            )

            logger.info(f"Position closed: {symbol} PnL: ${trade_record.realized_pnl:.2f} ({reason})")

    async def _scale_out_position(self, position):
        """Scale out of position."""
        exit_order = await self.execution_engine.scale_out(position, 0.5)

        if exit_order and exit_order.status.value == 'FILLED':
            pnl = self.portfolio.scale_out_position(position.symbol, exit_order, 0.5)
            logger.info(f"Scaled out 50% of {position.symbol}: PnL ${pnl:.2f}")

    async def _close_all_positions(self, reason: str):
        """Close all open positions (emergency)."""
        positions = self.portfolio.get_all_positions()
        for symbol in positions:
            await self._close_position(symbol, reason)

    def _update_dashboard(self):
        """Update dashboard with current state."""
        if not self.dashboard:
            return

        try:
            # Portfolio update
            stats = self.portfolio.get_statistics()
            self.dashboard.update_portfolio(stats)

            # Positions update
            positions = []
            for symbol, pos in self.portfolio.get_all_positions().items():
                positions.append({
                    'symbol': pos.symbol,
                    'side': pos.side.value,
                    'quantity': pos.quantity,
                    'entry_price': pos.entry_price,
                    'current_price': pos.current_price,
                    'unrealized_pnl': pos.unrealized_pnl,
                    'bars_held': pos.bars_held
                })
            self.dashboard.update_positions(positions)

            # Regime update
            for symbol in self._symbols:
                regime = self.feature_engine.get_regime(symbol)
                if regime:
                    self.dashboard.update_regime({
                        'symbol': regime.symbol,
                        'regime_type': regime.regime_type.value,
                        'trading_allowed': regime.trading_allowed,
                        'adx': regime.adx,
                        'hurst': regime.hurst,
                        'atr_ratio': regime.atr_ratio,
                        'spread': regime.spread
                    })
                    break  # Only show first symbol for now

            # Risk metrics update
            portfolio_state = self.portfolio.get_state()
            risk_metrics = self.risk_manager.get_risk_metrics(portfolio_state)
            self.dashboard.update_risk_metrics(risk_metrics)

            # Trades update
            trades = self.portfolio.get_trades(50)
            trade_dicts = []
            for t in trades:
                trade_dicts.append({
                    'id': t.id,
                    'symbol': t.symbol,
                    'side': t.side.value,
                    'entry_time': t.entry_time.isoformat() if t.entry_time else None,
                    'entry_price': t.entry_price,
                    'entry_quantity': t.entry_quantity,
                    'exit_time': t.exit_time.isoformat() if t.exit_time else None,
                    'exit_price': t.exit_price,
                    'realized_pnl': t.realized_pnl,
                    'holding_bars': t.holding_bars,
                    'exit_reason': t.exit_reason
                })
            self.dashboard.update_trades(trade_dicts)

            # Health update
            health = self.health_monitor.get_status()
            self.dashboard.update_health(health)

        except Exception as e:
            logger.error(f"Dashboard update error: {e}")

    async def shutdown(self):
        """Gracefully shutdown the bot."""
        logger.info("Shutting down...")
        self._running = False

        # Stop data feed
        if self.data_feed:
            await self.data_feed.stop()

        # Stop event bus
        await self.event_bus.stop()

        # Stop monitoring
        if self.alert_manager:
            self.alert_manager.telegram.shutdown_message()
            await self.alert_manager.stop()

        if self.health_monitor:
            await self.health_monitor.stop()

        # Stop dashboard
        if self.dashboard:
            self.dashboard.stop()

        # Disconnect exchange
        if self.exchange:
            await self.exchange.disconnect()

        # Close database
        if self.database:
            await self.database.disconnect()

        logger.info("Shutdown complete")


async def main():
    """Main entry point."""
    # Set up logging
    setup_logging(level='INFO', log_file='logs/bot.log', console=True)

    # Create and run bot
    bot = MeanReversionBot()

    # Handle shutdown signals
    loop = asyncio.get_event_loop()

    def signal_handler():
        logger.info("Shutdown signal received")
        asyncio.create_task(bot.shutdown())

    # Register signal handlers (Unix only)
    if sys.platform != 'win32':
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, signal_handler)

    try:
        await bot.initialize()
        await bot.run()
    except KeyboardInterrupt:
        logger.info("Keyboard interrupt received")
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
    finally:
        await bot.shutdown()


if __name__ == '__main__':
    asyncio.run(main())

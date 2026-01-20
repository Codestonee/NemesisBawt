"""
Persistence layer using SQLite for state recovery and trade logging.
"""
import aiosqlite
import json
import logging
from typing import Dict, List, Optional, Any
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class Database:
    """
    Async SQLite database for persisting bot state and trade history.
    """

    def __init__(self, db_path: str = "data/mean_reversion.db"):
        self.db_path = db_path
        self._db: aiosqlite.Connection = None

    async def connect(self):
        """Initialize database connection and create tables."""
        # Ensure directory exists
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row

        await self._create_tables()
        logger.info(f"Database connected: {self.db_path}")

    async def disconnect(self):
        """Close database connection."""
        if self._db:
            await self._db.close()
            logger.info("Database disconnected")

    async def _create_tables(self):
        """Create database tables."""
        await self._db.executescript("""
            -- Orders table
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                order_type TEXT NOT NULL,
                quantity REAL NOT NULL,
                price REAL,
                status TEXT NOT NULL,
                filled_quantity REAL DEFAULT 0,
                average_price REAL,
                exchange_order_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            -- Trades table (completed round-trips)
            CREATE TABLE IF NOT EXISTS trades (
                id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                entry_time TEXT NOT NULL,
                entry_price REAL NOT NULL,
                entry_quantity REAL NOT NULL,
                exit_time TEXT,
                exit_price REAL,
                exit_quantity REAL,
                realized_pnl REAL DEFAULT 0,
                fees REAL DEFAULT 0,
                holding_bars INTEGER DEFAULT 0,
                exit_reason TEXT,
                max_favorable REAL DEFAULT 0,
                max_adverse REAL DEFAULT 0,
                metadata TEXT
            );

            -- Positions table (active positions)
            CREATE TABLE IF NOT EXISTS positions (
                symbol TEXT PRIMARY KEY,
                side TEXT NOT NULL,
                quantity REAL NOT NULL,
                entry_price REAL NOT NULL,
                current_price REAL NOT NULL,
                entry_time TEXT NOT NULL,
                entry_zscore REAL DEFAULT 0,
                stop_loss REAL,
                take_profit REAL,
                bars_held INTEGER DEFAULT 0,
                unrealized_pnl REAL DEFAULT 0,
                scale_out_executed INTEGER DEFAULT 0
            );

            -- Candles cache for fast startup
            CREATE TABLE IF NOT EXISTS candles (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume REAL NOT NULL,
                PRIMARY KEY (symbol, timeframe, timestamp)
            );

            -- Bot state for recovery
            CREATE TABLE IF NOT EXISTS bot_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            -- Performance snapshots
            CREATE TABLE IF NOT EXISTS performance (
                timestamp TEXT PRIMARY KEY,
                equity REAL NOT NULL,
                balance REAL NOT NULL,
                unrealized_pnl REAL DEFAULT 0,
                realized_pnl_day REAL DEFAULT 0,
                trades_day INTEGER DEFAULT 0,
                win_rate REAL DEFAULT 0,
                drawdown REAL DEFAULT 0
            );

            -- Create indexes
            CREATE INDEX IF NOT EXISTS idx_orders_symbol ON orders(symbol);
            CREATE INDEX IF NOT EXISTS idx_trades_symbol ON trades(symbol);
            CREATE INDEX IF NOT EXISTS idx_trades_entry_time ON trades(entry_time);
            CREATE INDEX IF NOT EXISTS idx_candles_symbol_time ON candles(symbol, timeframe);
        """)
        await self._db.commit()

    # Order operations
    async def save_order(self, order: Dict):
        """Save or update an order."""
        await self._db.execute("""
            INSERT OR REPLACE INTO orders
            (id, symbol, side, order_type, quantity, price, status,
             filled_quantity, average_price, exchange_order_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            order['id'],
            order['symbol'],
            order['side'],
            order['order_type'],
            order['quantity'],
            order.get('price'),
            order['status'],
            order.get('filled_quantity', 0),
            order.get('average_price'),
            order.get('exchange_order_id'),
            order.get('created_at', datetime.utcnow().isoformat()),
            datetime.utcnow().isoformat()
        ))
        await self._db.commit()

    async def get_open_orders(self, symbol: str = None) -> List[Dict]:
        """Get open orders."""
        if symbol:
            cursor = await self._db.execute(
                "SELECT * FROM orders WHERE status IN ('NEW', 'OPEN', 'PARTIAL_FILLED') AND symbol = ?",
                (symbol,)
            )
        else:
            cursor = await self._db.execute(
                "SELECT * FROM orders WHERE status IN ('NEW', 'OPEN', 'PARTIAL_FILLED')"
            )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    # Trade operations
    async def save_trade(self, trade: Dict):
        """Save a completed trade."""
        await self._db.execute("""
            INSERT OR REPLACE INTO trades
            (id, symbol, side, entry_time, entry_price, entry_quantity,
             exit_time, exit_price, exit_quantity, realized_pnl, fees,
             holding_bars, exit_reason, max_favorable, max_adverse, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            trade['id'],
            trade['symbol'],
            trade['side'],
            trade['entry_time'],
            trade['entry_price'],
            trade['entry_quantity'],
            trade.get('exit_time'),
            trade.get('exit_price'),
            trade.get('exit_quantity'),
            trade.get('realized_pnl', 0),
            trade.get('fees', 0),
            trade.get('holding_bars', 0),
            trade.get('exit_reason'),
            trade.get('max_favorable', 0),
            trade.get('max_adverse', 0),
            json.dumps(trade.get('metadata', {}))
        ))
        await self._db.commit()

    async def get_trades(self, symbol: str = None, limit: int = 100) -> List[Dict]:
        """Get trade history."""
        if symbol:
            cursor = await self._db.execute(
                "SELECT * FROM trades WHERE symbol = ? ORDER BY entry_time DESC LIMIT ?",
                (symbol, limit)
            )
        else:
            cursor = await self._db.execute(
                "SELECT * FROM trades ORDER BY entry_time DESC LIMIT ?",
                (limit,)
            )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    # Position operations
    async def save_position(self, position: Dict):
        """Save active position."""
        await self._db.execute("""
            INSERT OR REPLACE INTO positions
            (symbol, side, quantity, entry_price, current_price, entry_time,
             entry_zscore, stop_loss, take_profit, bars_held, unrealized_pnl, scale_out_executed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            position['symbol'],
            position['side'],
            position['quantity'],
            position['entry_price'],
            position['current_price'],
            position['entry_time'],
            position.get('entry_zscore', 0),
            position.get('stop_loss'),
            position.get('take_profit'),
            position.get('bars_held', 0),
            position.get('unrealized_pnl', 0),
            1 if position.get('scale_out_executed') else 0
        ))
        await self._db.commit()

    async def delete_position(self, symbol: str):
        """Delete a closed position."""
        await self._db.execute("DELETE FROM positions WHERE symbol = ?", (symbol,))
        await self._db.commit()

    async def get_positions(self) -> List[Dict]:
        """Get all active positions."""
        cursor = await self._db.execute("SELECT * FROM positions")
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    # Candle operations
    async def save_candles(self, candles: List[Dict]):
        """Bulk save candles."""
        await self._db.executemany("""
            INSERT OR REPLACE INTO candles
            (symbol, timeframe, timestamp, open, high, low, close, volume)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (c['symbol'], c['timeframe'], c['timestamp'],
             c['open'], c['high'], c['low'], c['close'], c['volume'])
            for c in candles
        ])
        await self._db.commit()

    async def get_candles(
        self,
        symbol: str,
        timeframe: str,
        limit: int = 500
    ) -> List[Dict]:
        """Get cached candles."""
        cursor = await self._db.execute("""
            SELECT * FROM candles
            WHERE symbol = ? AND timeframe = ?
            ORDER BY timestamp DESC LIMIT ?
        """, (symbol, timeframe, limit))
        rows = await cursor.fetchall()
        return [dict(row) for row in reversed(rows)]

    # State operations
    async def save_state(self, key: str, value: Any):
        """Save bot state value."""
        await self._db.execute("""
            INSERT OR REPLACE INTO bot_state (key, value, updated_at)
            VALUES (?, ?, ?)
        """, (key, json.dumps(value), datetime.utcnow().isoformat()))
        await self._db.commit()

    async def get_state(self, key: str, default: Any = None) -> Any:
        """Get bot state value."""
        cursor = await self._db.execute(
            "SELECT value FROM bot_state WHERE key = ?", (key,)
        )
        row = await cursor.fetchone()
        if row:
            return json.loads(row['value'])
        return default

    # Performance operations
    async def save_performance_snapshot(self, metrics: Dict):
        """Save performance snapshot."""
        await self._db.execute("""
            INSERT INTO performance
            (timestamp, equity, balance, unrealized_pnl, realized_pnl_day,
             trades_day, win_rate, drawdown)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            datetime.utcnow().isoformat(),
            metrics['equity'],
            metrics['balance'],
            metrics.get('unrealized_pnl', 0),
            metrics.get('realized_pnl_day', 0),
            metrics.get('trades_day', 0),
            metrics.get('win_rate', 0),
            metrics.get('drawdown', 0)
        ))
        await self._db.commit()

    async def get_performance_history(self, hours: int = 24) -> List[Dict]:
        """Get performance history."""
        cursor = await self._db.execute("""
            SELECT * FROM performance
            WHERE timestamp > datetime('now', ?)
            ORDER BY timestamp ASC
        """, (f'-{hours} hours',))
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def get_trade_statistics(self) -> Dict:
        """Get aggregate trade statistics."""
        cursor = await self._db.execute("""
            SELECT
                COUNT(*) as total_trades,
                SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN realized_pnl < 0 THEN 1 ELSE 0 END) as losses,
                SUM(realized_pnl) as total_pnl,
                AVG(realized_pnl) as avg_pnl,
                AVG(CASE WHEN realized_pnl > 0 THEN realized_pnl END) as avg_win,
                AVG(CASE WHEN realized_pnl < 0 THEN realized_pnl END) as avg_loss,
                AVG(holding_bars) as avg_holding_bars
            FROM trades
            WHERE exit_time IS NOT NULL
        """)
        row = await cursor.fetchone()
        return dict(row) if row else {}

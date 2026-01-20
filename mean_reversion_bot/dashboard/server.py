"""
Flask dashboard server with real-time WebSocket updates.
"""
import asyncio
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from flask import Flask, render_template_string, jsonify, request
from flask_socketio import SocketIO, emit

logger = logging.getLogger(__name__)


class DashboardServer:
    """
    Real-time dashboard server with WebSocket support.

    Features:
    - Live portfolio metrics
    - Real-time trade updates
    - Position monitoring
    - Performance charts
    - Risk metrics display
    """

    def __init__(
        self,
        host: str = '127.0.0.1',
        port: int = 8080,
        bot_reference: Any = None
    ):
        self.host = host
        self.port = port
        self.bot = bot_reference

        # Flask app
        self.app = Flask(__name__)
        self.app.config['SECRET_KEY'] = 'mean-reversion-bot-secret'
        self.socketio = SocketIO(self.app, cors_allowed_origins="*", async_mode='threading')

        # State cache for dashboard
        self._state_cache: Dict = {
            'portfolio': {},
            'positions': [],
            'signals': [],
            'trades': [],
            'risk_metrics': {},
            'regime': {},
            'health': {},
            'settings': {}
        }

        self._setup_routes()
        self._setup_socketio()

        self._running = False
        self._server_thread: Optional[threading.Thread] = None

    def _setup_routes(self):
        """Set up Flask routes."""

        @self.app.route('/')
        def index():
            return render_template_string(DASHBOARD_HTML)

        @self.app.route('/api/state')
        def get_state():
            return jsonify(self._state_cache)

        @self.app.route('/api/portfolio')
        def get_portfolio():
            return jsonify(self._state_cache.get('portfolio', {}))

        @self.app.route('/api/positions')
        def get_positions():
            return jsonify(self._state_cache.get('positions', []))

        @self.app.route('/api/trades')
        def get_trades():
            limit = request.args.get('limit', 50, type=int)
            trades = self._state_cache.get('trades', [])[-limit:]
            return jsonify(trades)

        @self.app.route('/api/health')
        def get_health():
            return jsonify(self._state_cache.get('health', {}))

        @self.app.route('/api/settings', methods=['GET', 'POST'])
        def settings():
            if request.method == 'POST':
                # Update settings (placeholder)
                return jsonify({'status': 'ok'})
            return jsonify(self._state_cache.get('settings', {}))

    def _setup_socketio(self):
        """Set up SocketIO events."""

        @self.socketio.on('connect')
        def handle_connect():
            logger.info(f"Dashboard client connected")
            # Send current state on connect
            emit('state_update', self._state_cache)

        @self.socketio.on('disconnect')
        def handle_disconnect():
            logger.info(f"Dashboard client disconnected")

        @self.socketio.on('request_state')
        def handle_request_state():
            emit('state_update', self._state_cache)

    def start(self):
        """Start the dashboard server in a background thread."""
        if self._running:
            return

        self._running = True

        def run_server():
            self.socketio.run(
                self.app,
                host=self.host,
                port=self.port,
                debug=False,
                use_reloader=False,
                log_output=False
            )

        self._server_thread = threading.Thread(target=run_server, daemon=True)
        self._server_thread.start()

        logger.info(f"Dashboard started at http://{self.host}:{self.port}")

    def stop(self):
        """Stop the dashboard server."""
        self._running = False
        logger.info("Dashboard stopped")

    # State update methods
    def update_portfolio(self, portfolio_data: Dict):
        """Update portfolio state."""
        self._state_cache['portfolio'] = portfolio_data
        self._broadcast('portfolio_update', portfolio_data)

    def update_positions(self, positions: list):
        """Update positions."""
        self._state_cache['positions'] = positions
        self._broadcast('positions_update', positions)

    def update_signals(self, signals: list):
        """Update recent signals."""
        self._state_cache['signals'] = signals
        self._broadcast('signals_update', signals)

    def add_trade(self, trade: Dict):
        """Add new trade to history."""
        trades = self._state_cache.get('trades', [])
        trades.append(trade)
        # Keep last 100 trades
        self._state_cache['trades'] = trades[-100:]
        self._broadcast('trade_update', trade)

    def update_risk_metrics(self, metrics: Dict):
        """Update risk metrics."""
        self._state_cache['risk_metrics'] = metrics
        self._broadcast('risk_update', metrics)

    def update_regime(self, regime: Dict):
        """Update market regime state."""
        self._state_cache['regime'] = regime
        self._broadcast('regime_update', regime)

    def update_health(self, health: Dict):
        """Update system health."""
        self._state_cache['health'] = health
        self._broadcast('health_update', health)

    def update_candle(self, candle: Dict):
        """Send candle update for charting."""
        self._broadcast('candle_update', candle)

    def _broadcast(self, event: str, data: Any):
        """Broadcast event to all connected clients."""
        if self._running:
            self.socketio.emit(event, data)


# Dashboard HTML template
DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Mean Reversion Bot Dashboard</title>
    <script src="https://cdn.socket.io/4.5.4/socket.io.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        :root {
            --bg-primary: #0d1117;
            --bg-secondary: #161b22;
            --bg-tertiary: #21262d;
            --border-color: #30363d;
            --text-primary: #f0f6fc;
            --text-secondary: #8b949e;
            --accent-green: #3fb950;
            --accent-red: #f85149;
            --accent-blue: #58a6ff;
            --accent-yellow: #d29922;
            --accent-purple: #a371f7;
        }

        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
            background: var(--bg-primary);
            color: var(--text-primary);
            min-height: 100vh;
        }

        .header {
            background: var(--bg-secondary);
            border-bottom: 1px solid var(--border-color);
            padding: 16px 24px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }

        .header h1 {
            font-size: 20px;
            font-weight: 600;
            display: flex;
            align-items: center;
            gap: 10px;
        }

        .header h1 .logo {
            width: 32px;
            height: 32px;
            background: linear-gradient(135deg, var(--accent-blue), var(--accent-purple));
            border-radius: 8px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 18px;
        }

        .status-badge {
            padding: 6px 12px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 500;
            display: flex;
            align-items: center;
            gap: 6px;
        }

        .status-badge.healthy {
            background: rgba(63, 185, 80, 0.15);
            color: var(--accent-green);
        }

        .status-badge.unhealthy {
            background: rgba(248, 81, 73, 0.15);
            color: var(--accent-red);
        }

        .status-badge .pulse {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: currentColor;
            animation: pulse 2s infinite;
        }

        @keyframes pulse {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.5; }
        }

        .dashboard {
            padding: 24px;
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 20px;
        }

        .card {
            background: var(--bg-secondary);
            border: 1px solid var(--border-color);
            border-radius: 12px;
            overflow: hidden;
        }

        .card-header {
            padding: 16px 20px;
            border-bottom: 1px solid var(--border-color);
            font-size: 14px;
            font-weight: 600;
            color: var(--text-secondary);
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }

        .card-body {
            padding: 20px;
        }

        .metric-card {
            grid-column: span 1;
        }

        .metric-value {
            font-size: 32px;
            font-weight: 700;
            margin-bottom: 4px;
        }

        .metric-value.positive { color: var(--accent-green); }
        .metric-value.negative { color: var(--accent-red); }
        .metric-value.neutral { color: var(--text-primary); }

        .metric-label {
            font-size: 13px;
            color: var(--text-secondary);
        }

        .metric-change {
            font-size: 12px;
            margin-top: 8px;
            display: flex;
            align-items: center;
            gap: 4px;
        }

        .wide-card {
            grid-column: span 2;
        }

        .full-width-card {
            grid-column: span 4;
        }

        .positions-table, .trades-table {
            width: 100%;
            border-collapse: collapse;
        }

        .positions-table th, .trades-table th {
            text-align: left;
            padding: 12px;
            border-bottom: 1px solid var(--border-color);
            color: var(--text-secondary);
            font-weight: 500;
            font-size: 12px;
            text-transform: uppercase;
        }

        .positions-table td, .trades-table td {
            padding: 12px;
            border-bottom: 1px solid var(--border-color);
            font-size: 13px;
        }

        .positions-table tr:last-child td,
        .trades-table tr:last-child td {
            border-bottom: none;
        }

        .side-badge {
            padding: 4px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: 600;
        }

        .side-badge.buy {
            background: rgba(63, 185, 80, 0.15);
            color: var(--accent-green);
        }

        .side-badge.sell {
            background: rgba(248, 81, 73, 0.15);
            color: var(--accent-red);
        }

        .regime-indicator {
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 16px;
            background: var(--bg-tertiary);
            border-radius: 8px;
            margin-bottom: 16px;
        }

        .regime-dot {
            width: 12px;
            height: 12px;
            border-radius: 50%;
        }

        .regime-dot.ranging { background: var(--accent-green); }
        .regime-dot.trending { background: var(--accent-red); }
        .regime-dot.volatile { background: var(--accent-yellow); }

        .progress-bar {
            height: 8px;
            background: var(--bg-tertiary);
            border-radius: 4px;
            overflow: hidden;
            margin-top: 8px;
        }

        .progress-bar-fill {
            height: 100%;
            border-radius: 4px;
            transition: width 0.3s ease;
        }

        .risk-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 16px;
        }

        .risk-item {
            padding: 12px;
            background: var(--bg-tertiary);
            border-radius: 8px;
        }

        .risk-item-label {
            font-size: 12px;
            color: var(--text-secondary);
            margin-bottom: 4px;
        }

        .risk-item-value {
            font-size: 18px;
            font-weight: 600;
        }

        .chart-container {
            height: 200px;
            position: relative;
        }

        .empty-state {
            text-align: center;
            padding: 40px;
            color: var(--text-secondary);
        }

        .empty-state-icon {
            font-size: 48px;
            margin-bottom: 16px;
            opacity: 0.5;
        }

        @media (max-width: 1400px) {
            .dashboard {
                grid-template-columns: repeat(2, 1fr);
            }
            .full-width-card {
                grid-column: span 2;
            }
        }

        @media (max-width: 768px) {
            .dashboard {
                grid-template-columns: 1fr;
            }
            .wide-card, .full-width-card {
                grid-column: span 1;
            }
        }
    </style>
</head>
<body>
    <header class="header">
        <h1>
            <span class="logo">⚡</span>
            Mean Reversion Bot
        </h1>
        <div class="status-badge healthy" id="status-badge">
            <span class="pulse"></span>
            <span id="status-text">Connected</span>
        </div>
    </header>

    <main class="dashboard">
        <!-- Equity -->
        <div class="card metric-card">
            <div class="card-header">Equity</div>
            <div class="card-body">
                <div class="metric-value neutral" id="equity">$0.00</div>
                <div class="metric-label">Total Account Value</div>
                <div class="metric-change" id="equity-change"></div>
            </div>
        </div>

        <!-- Daily PnL -->
        <div class="card metric-card">
            <div class="card-header">Daily P&L</div>
            <div class="card-body">
                <div class="metric-value neutral" id="daily-pnl">$0.00</div>
                <div class="metric-label">Today's Profit/Loss</div>
                <div class="metric-change" id="daily-pnl-pct">0.00%</div>
            </div>
        </div>

        <!-- Win Rate -->
        <div class="card metric-card">
            <div class="card-header">Win Rate</div>
            <div class="card-body">
                <div class="metric-value neutral" id="win-rate">0%</div>
                <div class="metric-label" id="win-loss-count">0W / 0L</div>
                <div class="progress-bar">
                    <div class="progress-bar-fill" id="win-rate-bar" style="width: 0%; background: var(--accent-green);"></div>
                </div>
            </div>
        </div>

        <!-- Open Positions -->
        <div class="card metric-card">
            <div class="card-header">Open Positions</div>
            <div class="card-body">
                <div class="metric-value neutral" id="position-count">0</div>
                <div class="metric-label" id="unrealized-pnl">Unrealized: $0.00</div>
            </div>
        </div>

        <!-- Positions Table -->
        <div class="card wide-card">
            <div class="card-header">Active Positions</div>
            <div class="card-body">
                <table class="positions-table">
                    <thead>
                        <tr>
                            <th>Symbol</th>
                            <th>Side</th>
                            <th>Size</th>
                            <th>Entry</th>
                            <th>Current</th>
                            <th>P&L</th>
                            <th>Bars</th>
                        </tr>
                    </thead>
                    <tbody id="positions-body">
                        <tr>
                            <td colspan="7" class="empty-state">
                                <div class="empty-state-icon">📊</div>
                                <div>No open positions</div>
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>

        <!-- Market Regime -->
        <div class="card wide-card">
            <div class="card-header">Market Regime</div>
            <div class="card-body">
                <div class="regime-indicator">
                    <div class="regime-dot ranging" id="regime-dot"></div>
                    <div>
                        <div style="font-weight: 600;" id="regime-type">Ranging</div>
                        <div style="font-size: 12px; color: var(--text-secondary);" id="regime-status">Trading Allowed</div>
                    </div>
                </div>
                <div class="risk-grid">
                    <div class="risk-item">
                        <div class="risk-item-label">ADX</div>
                        <div class="risk-item-value" id="adx-value">0.0</div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">Hurst</div>
                        <div class="risk-item-value" id="hurst-value">0.50</div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">ATR Ratio</div>
                        <div class="risk-item-value" id="atr-ratio">1.00</div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">Spread</div>
                        <div class="risk-item-value" id="spread-value">0.00%</div>
                    </div>
                </div>
            </div>
        </div>

        <!-- Risk Metrics -->
        <div class="card wide-card">
            <div class="card-header">Risk Metrics</div>
            <div class="card-body">
                <div class="risk-grid">
                    <div class="risk-item">
                        <div class="risk-item-label">Current Drawdown</div>
                        <div class="risk-item-value" id="drawdown" style="color: var(--accent-red);">0.0%</div>
                        <div class="progress-bar">
                            <div class="progress-bar-fill" id="drawdown-bar" style="width: 0%; background: var(--accent-red);"></div>
                        </div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">Daily Loss Used</div>
                        <div class="risk-item-value" id="daily-loss-used">0.0%</div>
                        <div class="progress-bar">
                            <div class="progress-bar-fill" id="daily-loss-bar" style="width: 0%; background: var(--accent-yellow);"></div>
                        </div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">Consecutive Losses</div>
                        <div class="risk-item-value" id="consecutive-losses">0</div>
                    </div>
                    <div class="risk-item">
                        <div class="risk-item-label">Daily Trades</div>
                        <div class="risk-item-value" id="daily-trades">0</div>
                    </div>
                </div>
            </div>
        </div>

        <!-- Equity Chart -->
        <div class="card wide-card">
            <div class="card-header">Equity Curve</div>
            <div class="card-body">
                <div class="chart-container">
                    <canvas id="equity-chart"></canvas>
                </div>
            </div>
        </div>

        <!-- Recent Trades -->
        <div class="card full-width-card">
            <div class="card-header">Recent Trades</div>
            <div class="card-body">
                <table class="trades-table">
                    <thead>
                        <tr>
                            <th>Time</th>
                            <th>Symbol</th>
                            <th>Side</th>
                            <th>Entry</th>
                            <th>Exit</th>
                            <th>Quantity</th>
                            <th>P&L</th>
                            <th>Bars Held</th>
                            <th>Reason</th>
                        </tr>
                    </thead>
                    <tbody id="trades-body">
                        <tr>
                            <td colspan="9" class="empty-state">
                                <div class="empty-state-icon">📈</div>
                                <div>No trades yet</div>
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>
    </main>

    <script>
        // Socket.IO connection
        const socket = io();
        let equityChart = null;
        let equityData = [];

        // Initialize chart
        function initChart() {
            const ctx = document.getElementById('equity-chart').getContext('2d');
            equityChart = new Chart(ctx, {
                type: 'line',
                data: {
                    labels: [],
                    datasets: [{
                        label: 'Equity',
                        data: [],
                        borderColor: '#58a6ff',
                        backgroundColor: 'rgba(88, 166, 255, 0.1)',
                        fill: true,
                        tension: 0.4,
                        pointRadius: 0
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false }
                    },
                    scales: {
                        x: {
                            display: false
                        },
                        y: {
                            grid: {
                                color: 'rgba(48, 54, 61, 0.5)'
                            },
                            ticks: {
                                color: '#8b949e'
                            }
                        }
                    }
                }
            });
        }

        // Format currency
        function formatCurrency(value) {
            return '$' + parseFloat(value).toFixed(2);
        }

        // Format percent
        function formatPercent(value) {
            return (parseFloat(value) * 100).toFixed(2) + '%';
        }

        // Update portfolio display
        function updatePortfolio(data) {
            if (!data) return;

            const equity = data.equity || 0;
            const dailyPnl = data.realized_pnl_today || 0;
            const winRate = data.win_rate || 0;
            const wins = data.wins || 0;
            const losses = data.losses || 0;
            const unrealizedPnl = data.unrealized_pnl || 0;
            const totalReturn = data.total_return || 0;

            document.getElementById('equity').textContent = formatCurrency(equity);
            document.getElementById('equity').className = 'metric-value ' + (totalReturn >= 0 ? 'positive' : 'negative');

            document.getElementById('daily-pnl').textContent = formatCurrency(dailyPnl);
            document.getElementById('daily-pnl').className = 'metric-value ' + (dailyPnl >= 0 ? 'positive' : 'negative');

            document.getElementById('win-rate').textContent = formatPercent(winRate);
            document.getElementById('win-loss-count').textContent = wins + 'W / ' + losses + 'L';
            document.getElementById('win-rate-bar').style.width = (winRate * 100) + '%';

            document.getElementById('unrealized-pnl').textContent = 'Unrealized: ' + formatCurrency(unrealizedPnl);

            // Update chart
            if (equityChart && equity > 0) {
                const now = new Date().toLocaleTimeString();
                equityChart.data.labels.push(now);
                equityChart.data.datasets[0].data.push(equity);

                // Keep last 50 points
                if (equityChart.data.labels.length > 50) {
                    equityChart.data.labels.shift();
                    equityChart.data.datasets[0].data.shift();
                }

                equityChart.update('none');
            }
        }

        // Update positions display
        function updatePositions(positions) {
            const tbody = document.getElementById('positions-body');
            document.getElementById('position-count').textContent = positions ? positions.length : 0;

            if (!positions || positions.length === 0) {
                tbody.innerHTML = `
                    <tr>
                        <td colspan="7" class="empty-state">
                            <div class="empty-state-icon">📊</div>
                            <div>No open positions</div>
                        </td>
                    </tr>
                `;
                return;
            }

            tbody.innerHTML = positions.map(pos => {
                const pnlClass = pos.unrealized_pnl >= 0 ? 'positive' : 'negative';
                const sideClass = pos.side === 'BUY' ? 'buy' : 'sell';
                return `
                    <tr>
                        <td><strong>${pos.symbol}</strong></td>
                        <td><span class="side-badge ${sideClass}">${pos.side}</span></td>
                        <td>${parseFloat(pos.quantity).toFixed(6)}</td>
                        <td>${formatCurrency(pos.entry_price)}</td>
                        <td>${formatCurrency(pos.current_price)}</td>
                        <td class="${pnlClass}">${formatCurrency(pos.unrealized_pnl)}</td>
                        <td>${pos.bars_held}</td>
                    </tr>
                `;
            }).join('');
        }

        // Update regime display
        function updateRegime(regime) {
            if (!regime) return;

            const dot = document.getElementById('regime-dot');
            const typeEl = document.getElementById('regime-type');
            const statusEl = document.getElementById('regime-status');

            const regimeType = regime.regime_type || 'UNKNOWN';
            const tradingAllowed = regime.trading_allowed;

            typeEl.textContent = regimeType.replace('_', ' ');
            statusEl.textContent = tradingAllowed ? 'Trading Allowed' : 'Trading Halted';
            statusEl.style.color = tradingAllowed ? 'var(--accent-green)' : 'var(--accent-red)';

            dot.className = 'regime-dot ' + (regimeType === 'RANGING' ? 'ranging' : regimeType.includes('TRENDING') ? 'trending' : 'volatile');

            document.getElementById('adx-value').textContent = (regime.adx || 0).toFixed(1);
            document.getElementById('hurst-value').textContent = (regime.hurst || 0.5).toFixed(2);
            document.getElementById('atr-ratio').textContent = (regime.atr_ratio || 1).toFixed(2);
            document.getElementById('spread-value').textContent = ((regime.spread || 0) * 100).toFixed(3) + '%';
        }

        // Update risk metrics display
        function updateRiskMetrics(metrics) {
            if (!metrics) return;

            const drawdown = (metrics.current_drawdown || 0) * 100;
            const dailyLoss = Math.abs(metrics.daily_pnl_pct || 0) * 100;
            const maxDrawdown = (metrics.max_drawdown_allowed || 0.15) * 100;
            const maxDailyLoss = (metrics.daily_loss_limit || 0.05) * 100;

            document.getElementById('drawdown').textContent = drawdown.toFixed(1) + '%';
            document.getElementById('drawdown-bar').style.width = (drawdown / maxDrawdown * 100) + '%';

            document.getElementById('daily-loss-used').textContent = dailyLoss.toFixed(1) + '%';
            document.getElementById('daily-loss-bar').style.width = (dailyLoss / maxDailyLoss * 100) + '%';

            document.getElementById('consecutive-losses').textContent = metrics.consecutive_losses || 0;
            document.getElementById('daily-trades').textContent = metrics.daily_trades || 0;
        }

        // Update trades display
        function updateTrades(trades) {
            const tbody = document.getElementById('trades-body');

            if (!trades || trades.length === 0) {
                tbody.innerHTML = `
                    <tr>
                        <td colspan="9" class="empty-state">
                            <div class="empty-state-icon">📈</div>
                            <div>No trades yet</div>
                        </td>
                    </tr>
                `;
                return;
            }

            tbody.innerHTML = trades.slice().reverse().slice(0, 20).map(trade => {
                const pnlClass = trade.realized_pnl >= 0 ? 'positive' : 'negative';
                const sideClass = trade.side === 'BUY' ? 'buy' : 'sell';
                const time = trade.exit_time ? new Date(trade.exit_time).toLocaleString() : '-';
                return `
                    <tr>
                        <td>${time}</td>
                        <td><strong>${trade.symbol}</strong></td>
                        <td><span class="side-badge ${sideClass}">${trade.side}</span></td>
                        <td>${formatCurrency(trade.entry_price)}</td>
                        <td>${formatCurrency(trade.exit_price || 0)}</td>
                        <td>${parseFloat(trade.entry_quantity).toFixed(6)}</td>
                        <td class="${pnlClass}">${formatCurrency(trade.realized_pnl || 0)}</td>
                        <td>${trade.holding_bars || 0}</td>
                        <td>${trade.exit_reason || '-'}</td>
                    </tr>
                `;
            }).join('');
        }

        // Socket event handlers
        socket.on('connect', () => {
            document.getElementById('status-badge').className = 'status-badge healthy';
            document.getElementById('status-text').textContent = 'Connected';
        });

        socket.on('disconnect', () => {
            document.getElementById('status-badge').className = 'status-badge unhealthy';
            document.getElementById('status-text').textContent = 'Disconnected';
        });

        socket.on('state_update', (state) => {
            updatePortfolio(state.portfolio);
            updatePositions(state.positions);
            updateRegime(state.regime);
            updateRiskMetrics(state.risk_metrics);
            updateTrades(state.trades);
        });

        socket.on('portfolio_update', updatePortfolio);
        socket.on('positions_update', updatePositions);
        socket.on('regime_update', updateRegime);
        socket.on('risk_update', updateRiskMetrics);
        socket.on('trade_update', (trade) => {
            // Fetch all trades on new trade
            socket.emit('request_state');
        });

        // Initialize
        document.addEventListener('DOMContentLoaded', () => {
            initChart();
            socket.emit('request_state');
        });

        // Refresh every 5 seconds
        setInterval(() => {
            socket.emit('request_state');
        }, 5000);
    </script>
</body>
</html>
"""

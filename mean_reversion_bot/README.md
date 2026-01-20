# Mean Reversion Crypto Trading Bot

An institutional-grade mean reversion trading bot for cryptocurrency markets, implementing statistical Z-score analysis with multi-factor confirmation and sophisticated risk management.

## Overview

This bot exploits crypto's tendency to overreact to short-term noise while reverting to fair value. The edge comes from:

1. **Statistical Z-Score Mean Reversion** — Primary alpha source
2. **Regime-Aware Gating** — Prevents trading in trending markets
3. **Microstructure Confirmation** — Orderbook imbalance + volume validation
4. **Volatility-Adjusted Position Sizing** — Survival over profit

## Features

- **Multi-Factor Signal Generation**: Z-score, RSI, Bollinger Bands with 5-point confirmation system
- **Regime Filtering**: ADX, Hurst exponent, ATR ratio, and liquidity checks
- **Risk Management**: Fixed fractional sizing, daily loss limits, max drawdown protection
- **Maker-First Execution**: Post-only orders with anti-chase logic
- **Real-Time Dashboard**: Beautiful web UI with live position monitoring
- **Telegram Alerts**: Trade notifications and risk alerts
- **Paper Trading Mode**: Test strategies without risking capital

## Quick Start

### 1. Install Dependencies

```bash
cd mean_reversion_bot
pip install -r requirements.txt
```

### 2. Configure Environment

Create `.env` file in the root directory:

```env
BINANCE_API_KEY=your_api_key
BINANCE_API_SECRET=your_api_secret
TELEGRAM_BOT_TOKEN=your_telegram_bot_token
TELEGRAM_CHAT_ID=your_telegram_chat_id
```

### 3. Review Configuration

Edit `config/config.yaml` to adjust:
- Trading symbols
- Strategy parameters
- Risk limits
- Paper trading settings

### 4. Run the Bot

```bash
python run_bot.py
```

The dashboard will be available at `http://127.0.0.1:8080`

## Architecture

```
mean_reversion_bot/
├── config/
│   └── config.yaml           # Strategy + risk parameters
├── core/
│   ├── events.py             # Event dataclasses
│   ├── event_bus.py          # Pub/sub system
│   ├── feature_engine.py     # Indicator calculations
│   ├── strategy_engine.py    # Signal generation
│   ├── risk_manager.py       # Risk checks + sizing
│   ├── execution_engine.py   # Order management
│   ├── portfolio.py          # Position + PnL tracking
│   └── persistence.py        # Database operations
├── exchange/
│   ├── exchange_api.py       # CCXT wrapper
│   └── data_feed.py          # WebSocket client
├── monitor/
│   ├── alerts.py             # Telegram notifications
│   └── health_check.py       # System health
├── dashboard/
│   └── server.py             # Web dashboard
├── utils/
│   ├── indicators.py         # Technical indicators
│   └── helpers.py            # Utility functions
└── run_bot.py                # Main entry point
```

## Strategy Details

### Signal Generation

The bot uses a Z-score based approach with multiple confirmation factors:

1. **Z-Score Entry**: When Z-score exceeds ±2.0 (configurable)
2. **RSI Confirmation**: RSI < 35 for longs, > 65 for shorts
3. **Volume Spike**: Volume > 1.5x average
4. **Orderbook Imbalance**: Bid/ask ratio > 0.3
5. **Reversal Candle**: First green candle after reds (for longs)

**Requires 3 of 5 confirmations to enter.**

### Regime Filtering

Mean reversion fails in trending markets. The bot checks:

- **ADX < 25**: No strong trend
- **Hurst < 0.5**: Anti-persistent (mean-reverting)
- **ATR Ratio 0.8-1.5**: Normal volatility
- **Spread < 0.15%**: Adequate liquidity

**Requires 3 of 4 checks to trade.**

### Exit Conditions

1. **Z-Score Return**: Exit when Z-score returns to 0
2. **Scale-Out**: 50% exit at halfway point
3. **Time Stop**: Exit after 30 bars with no reversion
4. **Regime Stop**: Exit if market becomes trending
5. **Stop Loss**: ATR-based stop (1.5x ATR)

### Risk Management

| Parameter | Default | Description |
|-----------|---------|-------------|
| Risk per trade | 1% | Max loss per position |
| Daily loss limit | 5% | Stop trading for the day |
| Max drawdown | 15% | Kill switch threshold |
| Max positions | 2 | Concurrent position limit |
| Max position size | 50% | Single position cap |
| Consecutive losses | 5 | Circuit breaker trigger |

## Dashboard

The web dashboard provides real-time monitoring:

- **Equity Curve**: Live performance chart
- **Active Positions**: Current holdings with P&L
- **Market Regime**: ADX, Hurst, ATR indicators
- **Risk Metrics**: Drawdown, daily loss, limits
- **Recent Trades**: Trade history with outcomes

## Configuration Reference

### Strategy Parameters

```yaml
strategy:
  name: mean_reversion
  timeframe: 5m
  lookback_period: 200      # Z-score calculation window
  entry_zscore: 2.0         # Entry threshold
  exit_zscore: 0.3          # Exit threshold
  rsi_period: 14
  rsi_oversold: 30
  rsi_overbought: 70
  confirmation_required: 3  # Out of 5
  time_stop_bars: 30
```

### Regime Filter Parameters

```yaml
regime_filter:
  adx_threshold: 25         # Max ADX for trading
  adx_halt_threshold: 35    # ADX to halt all trades
  hurst_threshold: 0.5      # Max Hurst for trading
  hurst_halt_threshold: 0.6 # Hurst to halt all trades
  atr_low_ratio: 0.8        # Min ATR ratio
  atr_high_ratio: 1.5       # Max ATR ratio
```

### Risk Parameters

```yaml
risk:
  risk_per_trade: 0.01      # 1%
  max_daily_loss: 0.05      # 5%
  max_drawdown: 0.15        # 15%
  max_positions: 2
  stop_atr_multiplier: 1.5
```

## Paper Trading

Paper trading is enabled by default. To switch to live trading:

```yaml
paper_trading:
  enabled: false
```

**WARNING**: Always paper trade for at least 30 days before going live.

## Monitoring

### Telegram Alerts

The bot sends alerts for:
- Trade opened/closed
- Daily summaries
- Risk limit warnings
- System errors

### Health Monitoring

The bot monitors:
- Data feed latency
- Order execution latency
- Error rates
- Component health

## Performance Targets

| Metric | Target |
|--------|--------|
| Win Rate | 55-65% |
| Avg Win | 0.5-2% |
| Avg Loss | 0.5-1% |
| Sharpe Ratio | >1.0 |
| Max Drawdown | <15% |

## Important Notes

1. **Survival First**: The bot prioritizes capital preservation over profit
2. **Regime Filtering**: Most important feature - prevents catastrophic losses in trends
3. **Small Position Sizes**: Start with $50-100 and scale up only after validation
4. **Paper Trade First**: Always test extensively before risking real capital

## Disclaimer

This bot is for educational and research purposes. Trading cryptocurrencies carries significant risk. Past performance does not guarantee future results. Only trade with capital you can afford to lose.

## License

MIT License

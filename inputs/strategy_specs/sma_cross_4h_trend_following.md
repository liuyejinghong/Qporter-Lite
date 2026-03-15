# Strategy Spec: SMA Cross 4H Trend Following

## Intent

Create a simple trend-following strategy for Binance USD-M BTCUSDT using a moving average crossover.

## Market

- Exchange: Binance USD-M Futures
- Symbol: BTCUSDT
- Preferred execution timeframes:
  - 1h
  - 4h
  - 1d

## Entry logic

- Compute a fast simple moving average and a slow simple moving average on close price
- Go long when the fast SMA crosses above the slow SMA
- Go short when the fast SMA crosses below the slow SMA

## Default parameters

- `fast_window`: 20
- `slow_window`: 60
- `quantity`: 0.001

## Constraints

- Strategy code must not call Binance APIs directly
- Exchange-specific fields must stay in the execution adapter layer
- Strategy should emit signals and order intents only

## Validation workflow

1. Generate `config/strategies/sma_cross.yaml`
2. Generate `src/qporter_lite/strategy/sma_cross.py`
3. Sync local data:
   - `qporter data sync --symbol BTCUSDT --timeframe 15m --years 3`
4. Run backtests on:
   - `15m`
   - `1h`
   - `4h`
   - `1d`
5. If the result is weak, run optimization across timeframe and parameters

## Expected output from the AI agent

- Strategy file
- Strategy YAML
- Short explanation of the chosen default timeframe
- Backtest summary in Chinese
- Optimization summary in Chinese if tuning is requested

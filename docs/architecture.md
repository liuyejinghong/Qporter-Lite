# Architecture

## Product path

QPorter Lite follows one fixed path:

1. Local backtest
2. Binance Testnet automated execution
3. Binance Live automated execution

It is not designed as a research platform or a multi-exchange orchestration system. The codebase is organized around making this one path reliable, inspectable, and easy for an AI coding agent to extend.

## High-level modules

### `config/`

Layered YAML configuration.

- `base.yaml`: shared defaults
- `env/*.yaml`: runtime mode overrides
- `strategies/*.yaml`: strategy-specific parameters and metadata

Runtime config is resolved by:

- `src/qporter_lite/config/loader.py`
- `src/qporter_lite/config/resolver.py`

Important config split:

- `parameters`: strategy-specific signal parameters
- `trade_management`: generic trade lifecycle controls shared across strategies

### `strategy/`

Strategy code is isolated from exchange details.

- `StrategyBase` defines the strategy contract
- strategies emit `SignalEvent`
- strategies convert signals into `OrderIntent`
- strategies do not call exchange APIs directly

Built-in strategies:

- `sma_cross`
- `donchian_breakout`

### `strategy_registry/`

Strategy metadata is file-first, not database-first.

- scans `config/strategies/*.yaml`
- builds a registry view for CLI usage
- supports `list`, `show`, `scaffold`, and `archive`

### `data/`

Market data is stored locally as CSV and indexed by a small catalog.

- source: Binance USD-M public klines
- local storage: `data/raw/binance_usdm/<symbol>/<timeframe>.csv`
- catalog: `data/catalog.json`
- transforms: validation and resampling

Current default workflow:

- local cache keeps up to 3 years of data
- backtests evaluate the most recent 1 year by default
- strategy warmup bars are preloaded automatically

### `backtest/`

The backtest module is the main local execution environment.

- `broker.py`: minimal broker simulator
- `engine.py`: strategy + broker loop
- `metrics.py`: summary statistics
- `report.py`: JSON report and Chinese human-readable summary

Current backtest behavior:

- supports long/short intent handling
- supports `market`, `limit`, `stop`
- tracks cash, equity, realized pnl, and fees
- supports generic trade management controls for `stop_loss_pct`, `take_profit_pct`, `trailing_stop_pct`, `max_holding_bars`, `cooldown_bars`, and `confirm_bars`
- writes JSON and `.summary.txt` artifacts

### `optimize/`

Optimization builds on the backtest module.

- `grid_search.py`: deterministic parameter scan
- `random_search.py`: seeded random sampling
- `runner.py`: multi-timeframe search runner and leaderboard rendering

Current optimize behavior:

- can search strategy parameters
- can search generic trade management parameters
- can search execution timeframe together with parameters
- currently supports `15m`, `1h`, `4h`, `1d`
- supports `Optuna` as an optional advanced path when the `optimize` extra dependency is installed

Optimization config is split into:

- `parameter_space`: strategy-specific search dimensions
- `trade_management_parameter_space`: generic shared search dimensions

### `execution/`

Execution code is split into unified contracts and exchange-specific normalization.

- `base.py`: exchange-agnostic execution models
- `client.py`: execution-client abstraction plus env/file/static/remote client implementations
- `modes.py`: backtest / testnet / live policies
- `ccxt_binance_usdm.py`: Binance-specific field normalization
- `testnet.py`: testnet execution/status orchestration over normalized clients
- `live.py`: BinanceLiveExecutor with 5 safety gates
- `auto_run_live.py`: run_live_strategy_once orchestration
- `emergency.py`: live safety checks
- `reconciler.py`: local execution control state

Important boundary:

- exchange-specific fields must stay inside adapter code
- client code fetches raw execution payloads
- adapter code normalizes raw payloads
- strategy and shared core modules only consume normalized models

Current execution behavior:

- `exec status`, `exec healthcheck`, `exec reconcile` use a shared normalized testnet snapshot path
- testnet snapshot sources can come from env, file, static, or remote clients
- `QPORTER_TESTNET_REMOTE=1` switches the default testnet snapshot path to the Binance Testnet REST reader
- the remote read path currently covers account, position-risk, and open-order snapshots without changing CLI callers
- the same remote client boundary now supports signed testnet order submission for market, limit, and stop-style intents
- reconcile state persists richer account balance/equity plus open-order and position details for later inspection
- `exec cancel` and `exec flatten` now expose operator-facing order cancellation and position-flattening actions over the same executor path
- `exec order` exposes a manual operator order path with dry-run-by-default behavior
- `exec testnet <strategy_id>` now runs a one-shot automated strategy evaluation over recent local data and can submit resulting intents to Binance Testnet
- `exec testnet-loop <strategy_id>` can repeat the one-shot automated path for a bounded number of cycles
- `exec serve-testnet <strategy_id>` is the intended VPS-style long-running runner: it refreshes local market data, waits for a new bar, and only then executes the strategy
- loop runs now write their own aggregate report artifact and can emit a notifier payload when blocked runs appear
- `exec reconcile` now prints previous local state versus current remote snapshot divergences instead of only raw counts
- non-dry-run `exec order` is now gated on clean reconcile state, remote mode enabled, and emergency-stop being off
- active reconcile divergence now propagates as explicit `reconcile_status=diverged` state and degrades `exec healthcheck`
- automated testnet runs now persist a simple signal fingerprint so repeated runs on the same unchanged signal do not keep resubmitting orders
- reconcile persists remote snapshot metadata such as source, order count, position count, warnings, and errors
- remote client interfaces are separated from adapters, so exchange reads/writes can evolve without changing CLI flows
- `exec live <strategy_id>` runs a one-shot automated strategy evaluation and can submit resulting intents to Binance Live
- `exec live-loop <strategy_id>` repeats the one-shot automated path for a bounded number of cycles on Binance Live
- `exec serve-live <strategy_id>` is the long-running live service runner
- live execution is protected by 5 safety gates: read-only mode, live confirmation flag, emergency stop, daily loss circuit breaker, and reconcile checks
- `QPORTER_LIVE_REMOTE=1` is required for real Binance Live API calls
- `max_daily_loss_pct` (default 0.05) provides a hard circuit breaker for live execution

### `logging/`

Structured events are written as JSON Lines.

- `setup.py`: generic log event model and JSONL writer
- `audit.py`: audit-specific writer

### `services/`

Operator-facing helpers.

- `doctor.py`: self-checks
- `onboard.py`: guided setup summary
- `notifier.py`: Telegram Bot API client for `sendMessage` and `getUpdates`
- `telegram_gateway.py`: long-poll Telegram command gateway with authorized-chat enforcement

Telegram control boundary:

- read-only status commands are intended to be directly callable from the authorized chat
- state-changing testnet emergency controls currently use an inline confirmation token
- live-sensitive actions should remain outside Telegram scope until a stronger approval workflow is implemented
- see `docs/telegram_approval_policy.md` for the policy contract that implementation should enforce

Current ops behavior:

- `doctor` reports config/env health plus latest backtest and optimize artifacts
- `doctor` now surfaces execution-state presence, last reconcile/healthcheck timestamps, and divergence count
- `onboard` summarizes artifact visibility, testnet snapshot mode, and current execution divergence count
- `onboard` recommends current execution commands, including `exec status` and `exec order`

## CLI structure

Implemented CLI groups:

- `qporter strategy ...`
- `qporter data ...`
- `qporter backtest ...`
- `qporter optimize ...`
- `qporter report ...`
- `qporter exec ...`
- `qporter doctor`
- `qporter onboard`
- `qporter status`
- `qporter healthcheck`

## Current local workflow

Recommended local workflow for a built-in strategy:

1. `qporter doctor`
2. `qporter data sync --symbol BTCUSDT --timeframe 15m --years 3`
3. `qporter data validate --symbol BTCUSDT --timeframe 15m`
4. `qporter backtest run sma_cross --symbol BTCUSDT --timeframe 4h`
5. `qporter optimize run sma_cross --method random --symbol BTCUSDT --timeframes 15m,1h,4h,1d`
6. `qporter report latest --kind all`

Current data-operator behavior:

- `qporter data validate` prints validation status, row count, start/end timestamps, and detected gap count
- OHLCV validation checks required columns, timestamp ordering, duplicates, and OHLC bounds
- timestamp gaps are surfaced as operator-readable warnings instead of being silently ignored
- `qporter data catalog` prints a top-level summary before the per-file rows

Current artifact-consumption behavior:

- `qporter report latest` shows the latest backtest and optimize artifacts without manually opening files
- `qporter report show <run_id>` resolves a stored artifact by run id or file path
- both commands print the artifact path plus the human-readable summary text when available

## Current boundaries

What is complete enough for local use:

- local data cache
- local backtest
- local optimization
- local operator checks
- local execution controls
- Binance Testnet execution
- Binance Live execution with 5 safety gates

What is still partial:

- richer execution command coverage beyond stop/status/healthcheck/reconcile/order/cancel/flatten/live/live-loop/serve-live
- advanced execution reconciliation
- stricter policy automation around reconcile divergence handling is still basic
- richer Optuna usage still depends on the optional dependency being installed in the environment

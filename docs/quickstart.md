# Quickstart

## Local setup

1. Create a virtual environment and install the package with `pip install -e .`
2. Copy `.env.example` to `.env`
3. Run `qporter doctor`
4. Run `qporter strategy list`

## Optional dependency groups

Base local workflow:

```bash
pip install -e .
```

If you want advanced optimization with Optuna:

```bash
pip install -e '.[optimize]'
```

Without this optional dependency, `--method optuna` will not run.

## Local backtest workflow

1. Sync local Binance USD-M market data:

```bash
QPORTER_ALLOW_INSECURE_SSL=1 qporter data sync --symbol BTCUSDT --timeframe 15m --years 3
```

2. Validate the local cache:

```bash
qporter data validate --symbol BTCUSDT --timeframe 15m
```

This command now reports whether validation passed, how many rows were found, the covered time range, and whether timestamp gaps were detected.

3. Run a built-in strategy backtest:

```bash
qporter backtest run sma_cross --symbol BTCUSDT --timeframe 4h
```

4. Run a multi-timeframe optimization pass:

```bash
qporter optimize run sma_cross --method random --symbol BTCUSDT --timeframes 15m,1h,4h,1d
```

5. If you want advanced optimization, install the optional dependency and run:

```bash
pip install -e '.[optimize]'
qporter optimize run sma_cross --method optuna --symbol BTCUSDT
```

6. Inspect the latest generated artifacts:

```bash
qporter report latest --kind all
```

7. If you want `exec status/healthcheck/reconcile` to read directly from Binance Testnet instead of env/file snapshots:

```bash
QPORTER_TESTNET_REMOTE=1 qporter exec status --symbol BTCUSDT
```

8. Operator actions for the execution path:

```bash
qporter exec testnet sma_cross --symbol BTCUSDT --timeframe 1h
qporter exec testnet-loop sma_cross --symbol BTCUSDT --timeframe 1h --max-runs 3 --interval-seconds 60 --notify
qporter exec serve-testnet sma_cross --symbol BTCUSDT --timeframe 1h --poll-seconds 30 --notify
qporter telegram serve --poll-seconds 5 --fetch-timeout 20
qporter exec order --symbol BTCUSDT --side long --type market --quantity 0.01
qporter exec cancel --symbol BTCUSDT
qporter exec flatten --symbol BTCUSDT
qporter exec flatten --symbol BTCUSDT --no-dry-run
```

`qporter doctor` and `qporter onboard` now also surface execution-state and reconcile-divergence visibility, so they are the first place to look before manual testnet actions.

`qporter status` now also reports the persisted `testnet_service_health` and `telegram_gateway_health` view for VPS-style deployments. Treat `stale` or `degraded` as operator-actionable states, not as informational noise.

Non-dry-run `qporter exec order` now requires:

- `QPORTER_TESTNET_REMOTE=1`
- a prior reconcile state
- zero active reconcile divergences
- emergency stop not active

If reconcile divergence is active, `qporter exec healthcheck` will report `degraded` until the divergence is cleared.

Telegram operator commands:

```text
/ping
/status
/onboard
/doctor
/report_latest optimize
/strategy_list
/strategy_show sma_cross
/exec_status BTCUSDT
/exec_healthcheck BTCUSDT
/exec_reconcile BTCUSDT
/exec_cancel BTCUSDT CONFIRM
/exec_flatten BTCUSDT CONFIRM
/exec_stop manual intervention CONFIRM
```

Telegram approval policy:

- read-only commands are allowed directly from the authorized chat
- state-changing testnet emergency controls require explicit confirmation and prior status verification
- live-sensitive actions remain outside Telegram scope until a stronger approval workflow exists

See `docs/telegram_approval_policy.md` for the current operator boundary.

## Tuning semantics

- `调参` / `离散搜索调参`: use the discrete-search stack (`grid` / `random`)
- `自适应搜索调参` / `Optuna 调参`: use the adaptive-search stack (`optuna`)

Both should follow the same two-layer workflow:

1. first do a coarse scan across timeframe and core parameters
2. then narrow around the best region and rerun with the selected framework

In Codex-style environments, treat live progress as unreliable. Prefer telling the user the planned trial count or search size and the rough expected wait time before starting.

## Config shape

Strategy configs now separate two parameter layers:

- `parameters`: strategy-specific signal logic
- `trade_management`: shared controls such as `stop_loss_pct`, `take_profit_pct`, `trailing_stop_pct`, `max_holding_bars`, `cooldown_bars`, `confirm_bars`

Optimization config also separates:

- `parameter_space`: strategy-specific search dimensions
- `trade_management_parameter_space`: shared search dimensions that any strategy can reuse

## Notes

- Local cache defaults to up to 3 years of data
- `qporter data catalog` prints a summary of symbols, timeframes, and the latest cached end timestamp before listing entries
- `qporter report latest` and `qporter report show <run_id>` help inspect stored backtest and optimize outputs without opening JSON files manually
- Backtest defaults to the most recent 1 year
- Strategy warmup bars are automatically included
- Built-in strategies currently recommend `15m`, `1h`, `4h`, and `1d`, with `1h/4h` generally being more stable starting points

# Operator Promotion Runbook

This runbook defines the operator path for promoting a strategy through the fixed execution sequence:

1. backtest
2. testnet
3. live

Do not skip stages. A strategy that has not passed the backtest gate must not enter testnet. A strategy that has not passed the testnet gate must not be treated as live-ready.

## Promotion principles

- Keep every decision traceable to a `run_id`.
- Prefer explicit CLI checks over assumptions.
- Treat reconcile divergence, emergency stop, or unclear operator state as a stop signal.
- Use Telegram only as an operator control surface, not as a replacement for CLI verification.
- The repository provides a complete execution path from backtest to testnet to live.
- Use the `--confirm-live` flag for any real live order execution.

## Stage 1: Backtest gate

Goal: prove the strategy is configured, the market data is valid, and the result is worth forwarding to testnet review.

### Required checks

1. Verify environment and repo health:

```bash
qporter doctor
qporter strategy list
qporter strategy show <strategy_id>
```

2. Validate the target dataset:

```bash
qporter data validate --symbol BTCUSDT --timeframe <timeframe>
```

3. Run the backtest on the intended timeframe:

```bash
qporter backtest run <strategy_id> --symbol BTCUSDT --timeframe <timeframe>
```

4. Review the latest report:

```bash
qporter report latest --kind backtest
```

### Backtest promotion checklist

- A human-readable summary exists under `artifacts/backtests/<run_id>.summary.txt`.
- The report includes a concrete `run_id`.
- The tested timeframe matches the strategy's intended deployment timeframe.
- The operator can explain why the strategy should advance.
- If results are weak or unstable, tune first and repeat the backtest gate.

### Stop conditions

- Data validation reports gaps or other errors.
- The backtest fails to produce an artifact or `run_id`.
- The strategy only looks acceptable on an ad hoc timeframe that is not intended for deployment.
- The operator cannot explain the failure mode, drawdown shape, or signal behavior.

## Stage 2: Testnet gate

Goal: prove the strategy can run against the testnet execution path with explicit reconcile visibility and safety checks.

### Readiness checks before any non-dry-run testnet action

1. Verify operator state:

```bash
qporter onboard
qporter doctor
qporter exec status --symbol BTCUSDT
qporter exec healthcheck --symbol BTCUSDT
qporter exec reconcile --symbol BTCUSDT
```

2. Confirm these conditions are true:

- `QPORTER_TESTNET_REMOTE=1` is enabled when real remote status is required.
- `Execution last reconcile` is not `never`.
- `Execution reconcile status` is not diverged.
- `Execution divergence count` is `0`.
- Emergency stop is not active.

### Recommended promotion sequence

1. Start with a dry-run one-shot execution:

```bash
qporter exec testnet <strategy_id> --symbol BTCUSDT --timeframe <timeframe>
```

2. Capture the printed `run_id` from the summary and review the generated testnet artifact:

```bash
cat artifacts/runs/<run_id>.summary.txt
```

3. Run a bounded dry-run loop to confirm repeated behavior:

```bash
qporter exec testnet-loop <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --max-runs 3 --interval-seconds 60
```

4. Re-run status, healthcheck, and reconcile:

```bash
qporter status
qporter exec status --symbol BTCUSDT
qporter exec healthcheck --symbol BTCUSDT
qporter exec reconcile --symbol BTCUSDT
```

5. Only after dry-run behavior is understood and reconcile is clean, switch to a controlled non-dry-run testnet action.

Example:

```bash
qporter exec testnet <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --no-dry-run
```

6. For service-style verification, use the bounded or daemonized testnet service path:

```bash
qporter exec serve-testnet <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --poll-seconds 30 --max-cycles 5
```

### Testnet promotion checklist

- Every meaningful run produced a `run_id`.
- The operator reviewed `artifacts/runs/<run_id>.summary.txt` or `qporter report show <run_id>`.
- No active reconcile divergence remains after the validation cycle.
- `qporter status` does not show stale or degraded service health for the active testnet/Telegram operators.
- Any blocked order has an explicit safety reason, not an unexplained failure.
- Telegram replies and CLI outputs agree on current execution state.
- Emergency controls were verified before treating the setup as live-ready.

### Telegram operator checks

Use Telegram as a secondary control path after CLI verification:

```text
/ping
/status
/onboard
/doctor
/exec_status BTCUSDT
/exec_healthcheck BTCUSDT
/exec_reconcile BTCUSDT
```

High-risk commands require explicit confirmation and should only be used after state verification:

```text
/exec_cancel BTCUSDT CONFIRM
/exec_flatten BTCUSDT CONFIRM
/exec_stop manual intervention CONFIRM
```

Approval boundary:

- Read-only Telegram commands are allowed directly from the authorized chat.
- Testnet state-changing commands are emergency controls and require explicit confirmation after status verification.
- Live-sensitive actions remain blocked on Telegram until a stronger approval workflow exists.

See `docs/telegram_approval_policy.md` for the current policy baseline.

### Stop conditions

- `qporter exec healthcheck` reports degraded because reconcile divergence is active.
- Manual or automated non-dry-run orders are blocked by safety reasons such as `reconcile_required_before_manual_order` or `reconcile_divergence_active`.
- The operator cannot match a Telegram-triggered action to a CLI-visible state change.
- The testnet loop behaves inconsistently across repeated cycles and the cause is unclear.

## Stage 3: Live execution gate

Goal: promote the validated testnet setup to live execution with explicit safety gates and operator confirmation.

### Required live-readiness checks

1. Verify the operator can show all of the following:

- the final approved backtest `run_id`
- the final approved testnet `run_id`
- a clean reconcile state
- emergency stop procedure
- flatten and cancel procedure
- Telegram control path health

2. Confirm live-sensitive inputs are present and intentionally configured:

```bash
qporter onboard
qporter doctor
```

3. Review live safety gates (see `docs/live_safety.md` for details):

- read_only mode (default: true in live.yaml)
- live_confirmed (--confirm-live flag required)
- emergency_stop (shared with testnet)
- daily loss circuit breaker (max_daily_loss_pct, resets at UTC midnight)
- reconcile checks (same as testnet)

### Recommended promotion sequence

1. Start with a dry-run (read-only) one-shot execution:

```bash
qporter exec live <strategy_id> --symbol BTCUSDT --timeframe <timeframe>
```

2. Capture the printed `run_id` from the summary and review the generated live artifact:

```bash
cat artifacts/runs/<run_id>.summary.txt
```

3. Run a bounded dry-run loop to confirm repeated behavior:

```bash
qporter exec live-loop <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --max-runs 3 --interval-seconds 60
```

4. Only after dry-run behavior is understood and reconcile is clean, switch to a controlled live execution with confirmation:

```bash
qporter exec live <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --confirm-live
```

5. For long-running live service, use the serve-live command:

```bash
qporter exec serve-live <strategy_id> --symbol BTCUSDT --timeframe <timeframe> --confirm-live
```

### Live approval checklist

- The operator can identify the exact strategy, symbol, timeframe, and last validated `run_id` values.
- Promotion is based on explicit evidence from backtest and testnet, not on “it seems fine.”
- Emergency stop ownership is clear.
- The operator has a written rollback path: stop, cancel, flatten, reconcile, investigate.
- Any unresolved Telegram approval-policy gap is treated as a blocker for live approval.
- The `--confirm-live` flag is only used after the operator has verified the current state.

### Stop conditions

- Missing or ambiguous `run_id` lineage between backtest and testnet validation.
- Missing live credentials or unclear secret ownership.
- No clear human approval boundary for Telegram-triggered execution changes.
- No practiced emergency path for stop, cancel, flatten, and reconcile.
- Reconcile divergence detected during live execution.
- Daily loss circuit breaker triggered.

## Minimum operator evidence to record

Before promoting between stages, record:

- strategy id
- symbol
- timeframe
- current environment mode
- source `run_id`
- artifact path reviewed
- reconcile status
- explicit go/no-go decision

If any field is unknown, promotion stops until the operator can fill it in.

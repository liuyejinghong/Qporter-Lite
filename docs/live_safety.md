# Live Safety

Live execution must only happen after testnet validation.

See `docs/operator_promotion_runbook.md` for the operator promotion path that must be completed before any live approval discussion.

## Safety Gates

The BinanceLiveExecutor enforces 5 safety gates on every order:

1.  **Read-Only Mode**: Defaulted to `true` in `config/env/live.yaml`. When active, the executor logs intended orders but does not send them to the API.
2.  **Live Confirmation**: The `--confirm-live` CLI flag is required for real order execution. Without it, the system stays in a safe state.
3.  **Emergency Stop**: Shared with testnet. If the emergency stop is active, all order placement is blocked.
4.  **Daily Loss Circuit Breaker**: Controlled by `max_daily_loss_pct` (default 0.05). It resets at UTC midnight. If the daily loss exceeds this threshold, execution stops.
5.  **Reconcile Checks**: Verifies that the local state matches the exchange state before proceeding with new orders.

## Command Reference

### One-shot Execution
```bash
qporter exec live <strategy_id> --confirm-live
```

### Bounded Loop
```bash
qporter exec live-loop <strategy_id> --confirm-live
```

### Long-running Service
```bash
qporter exec serve-live <strategy_id> --confirm-live
```

All live commands accept `--max-daily-loss-pct` to override the default risk limit.

## Configuration

Live execution requires the following environment variables:
- `BINANCE_LIVE_API_KEY`
- `BINANCE_LIVE_API_SECRET`
- `QPORTER_LIVE_REMOTE=1` (Required for real API calls)

The `config/env/live.yaml` file contains the default safety settings:
```yaml
read_only: true
confirm_live: true
risk:
  max_daily_loss_pct: 0.05
```

## Emergency Stop Procedure

To stop all live execution immediately:
1. Set the emergency stop flag (if using a shared state/file).
2. Stop the `qporter-live` Docker service.
3. Revoke API keys in the Binance dashboard if necessary.

# Logging Spec

## Goal

QPorter Lite uses structured logs so operators and AI agents can answer:

- Why was an order submitted?
- What signal triggered it?
- Which run produced this result?
- Which strategy and symbol were involved?
- Was the system in backtest, testnet, or live mode?

## Format

Log files use JSON Lines (`.jsonl`).

One event per line.

Current writers:

- generic writer: `src/qporter_lite/logging/setup.py`
- audit writer: `src/qporter_lite/logging/audit.py`

## Required event fields

Every key event should contain at least:

- `timestamp`
- `level`
- `event_type`
- `run_id`
- `mode`
- `strategy_id`
- `symbol`
- `message`
- `payload`

## Event model

Current event model is `LogEvent`.

Example shape:

```json
{
  "timestamp": "2026-03-07T06:24:27.531409+00:00",
  "level": "INFO",
  "event_type": "audit_event",
  "run_id": "backtest_20260307T064303Z_f79dcdd6",
  "mode": "backtest",
  "strategy_id": "sma_cross",
  "symbol": "BTCUSDT",
  "message": "backtest completed",
  "payload": {
    "final_equity": 1005.0
  }
}
```

## Log channels

The repository reserves these channel directories:

- `logs/app/`
- `logs/strategy/`
- `logs/execution/`
- `logs/audit/`

Current minimum guidance:

- app-level lifecycle events go to `app`
- strategy-specific decision traces go to `strategy`
- order submission / reconcile / position events go to `execution`
- operator-significant and traceable decisions go to `audit`

## Event type guidance

Recommended event types:

- `backtest_started`
- `backtest_completed`
- `signal_generated`
- `order_intent_created`
- `order_submitted`
- `order_blocked`
- `reconcile_completed`
- `doctor_completed`
- `live_guard_blocked`
- `audit_event`

## Audit expectations

Audit events should preserve enough context to reconstruct:

- which strategy version ran
- which config was used
- which symbol and timeframe were involved
- what the system decided and why

The current code already supports writing these events in a structured way; future execution paths should reuse the same event fields instead of inventing new free-form strings.

## Human-readable outputs

Backtest results also produce a Chinese human-readable summary file:

- `artifacts/backtests/<run_id>.summary.txt`

This is not a replacement for structured logs. It is an operator-facing convenience layer.

## Future extensions

Still expected later:

- wiring execution/testnet/live flows to the shared log writers
- attaching config and strategy hashes to audit payloads
- standardized log rotation policy
- log tail CLI with channel filtering

from __future__ import annotations

import os
from pathlib import Path

from qporter_lite.execution.reconciler import load_execution_state
from qporter_lite.services.artifacts import describe_latest_artifact
from qporter_lite.services.runtime_status import (
    summarize_live_service,
    summarize_testnet_service,
)
from qporter_lite.services.telegram_gateway import (
    load_gateway_state,
    summarize_gateway_runtime,
)
from qporter_lite.strategy_registry.commands import list_strategies


def build_onboard_summary(root_dir: Path) -> list[str]:
    env_exists = (root_dir / ".env").exists()
    config_dir = root_dir / "config"
    backtest_artifact_dir = root_dir / "artifacts" / "backtests"
    optimize_artifact_dir = root_dir / "artifacts" / "optimizations"
    execution_state = load_execution_state(root_dir / "state")
    gateway_state = load_gateway_state(root_dir / "state")
    testnet_service = summarize_testnet_service(execution_state.details)
    live_service = summarize_live_service(execution_state.details)
    telegram_gateway = summarize_gateway_runtime(gateway_state)
    strategies = list_strategies(config_dir) if config_dir.exists() else []
    required_env = [
        "BINANCE_TESTNET_API_KEY",
        "BINANCE_TESTNET_API_SECRET",
        "BINANCE_LIVE_API_KEY",
        "BINANCE_LIVE_API_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
    ]
    missing_env = [key for key in required_env if not os.getenv(key)]

    summary = [
        f".env present: {'yes' if env_exists else 'no'}",
        f"Built-in strategies: {', '.join(strategies) if strategies else 'none found'}",
        f"Backtest artifacts: {describe_latest_artifact(backtest_artifact_dir)}",
        f"Optimization artifacts: {describe_latest_artifact(optimize_artifact_dir)}",
        "Testnet snapshot mode: "
        f"{'remote' if os.getenv('QPORTER_TESTNET_REMOTE', '').lower() in {'1', 'true', 'yes'} else 'env_or_file'}",
        f"Execution last reconcile: {execution_state.last_reconciled_at or 'never'}",
        f"Execution reconcile status: {execution_state.details.get('reconcile_status', 'unknown')}",
        "Execution divergence count: "
        f"{len(execution_state.details.get('reconcile_divergences', []))}",
        f"Testnet service health: {testnet_service['health']}",
        f"Testnet service run_id: {testnet_service['run_id']}",
        f"Testnet service last_seen_at: {testnet_service['last_seen_at']}",
        "Live snapshot mode: "
        f"{'remote' if os.getenv('QPORTER_LIVE_REMOTE', '').lower() in {'1', 'true', 'yes'} else 'env_or_file'}",
        f"Live service health: {live_service['health']}",
        f"Live service run_id: {live_service['run_id']}",
        f"Live service last_seen_at: {live_service['last_seen_at']}",
        f"Telegram gateway health: {telegram_gateway['health']}",
        f"Telegram gateway run_id: {telegram_gateway['run_id']}",
        f"Telegram gateway last_fetch_at: {telegram_gateway['last_fetch_at']}",
    ]
    if missing_env:
        summary.append(f"Missing environment variables: {', '.join(missing_env)}")
    else:
        summary.append("Missing environment variables: none")

    if not env_exists:
        summary.append(
            "Next step: copy `.env.example` to `.env` and fill the required values"
        )
    elif missing_env:
        summary.append(
            "Next step: export or fill the missing environment variables, then run `qporter doctor`"
        )
    else:
        summary.append(
            "Next step: run `qporter doctor`, then `qporter strategy list`, then start a backtest"
        )

    summary.append(
        "Backtest defaults: local data sync keeps up to 3 years; each backtest evaluates the most recent 1 year with strategy warmup bars preloaded"
    )
    summary.append(
        "Recommended commands: qporter doctor | qporter strategy list | qporter status | "
        "qporter exec status --symbol BTCUSDT | qporter exec order --symbol BTCUSDT --side long --type market --quantity 0.01"
    )
    return summary

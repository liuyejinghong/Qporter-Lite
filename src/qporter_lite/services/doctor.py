from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.config.resolver import load_optimize_config, resolve_strategy_config
from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide
from qporter_lite.core.models import (
    AccountSnapshot,
    OrderIntent,
    PositionSnapshot,
    SignalEvent,
    StrategyRuntimeConfig,
)
from qporter_lite.execution.reconciler import load_execution_state
from qporter_lite.services.artifacts import find_latest_artifact
from qporter_lite.services.runtime_status import (
    summarize_live_service,
    summarize_testnet_service,
)
from qporter_lite.services.telegram_gateway import (
    load_gateway_state,
    summarize_gateway_runtime,
)
from qporter_lite.strategy.base import StrategyBase
from qporter_lite.strategy_registry.scanner import scan_strategy_configs


class _DoctorSmokeStrategy(StrategyBase):
    strategy_id = "doctor_smoke"

    def __init__(self) -> None:
        self._fired = False

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if self._fired:
            return []
        self._fired = True
        return [
            SignalEvent(
                strategy_id=self.strategy_id,
                symbol="BTCUSDT",
                side=SignalSide.LONG,
                timestamp=pd.Timestamp("2024-01-01T00:00:00Z").to_pydatetime(),
                reason="doctor_smoke",
            )
        ]

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=SignalSide.LONG,
                order_type=OrderType.MARKET,
                quantity=1.0,
            )
            for _ in signals
        ]


def run_doctor(root_dir: Path) -> list[str]:
    config_dir = root_dir / "config"
    backtest_artifact_dir = root_dir / "artifacts" / "backtests"
    optimize_artifact_dir = root_dir / "artifacts" / "optimizations"
    execution_state = load_execution_state(root_dir / "state")
    gateway_state = load_gateway_state(root_dir / "state")
    testnet_service = summarize_testnet_service(execution_state.details)
    live_service = summarize_live_service(execution_state.details)
    telegram_gateway = summarize_gateway_runtime(gateway_state)
    checks: list[tuple[str, str]] = []

    checks.append(
        _format_check(".env file", (root_dir / ".env").exists(), "present", "missing")
    )
    checks.append(
        _format_check(
            ".env.example", (root_dir / ".env.example").exists(), "present", "missing"
        )
    )

    required_env = [
        "BINANCE_TESTNET_API_KEY",
        "BINANCE_TESTNET_API_SECRET",
        "BINANCE_LIVE_API_KEY",
        "BINANCE_LIVE_API_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
    ]
    for key in required_env:
        checks.append(
            _format_check(f"env {key}", bool(os.getenv(key)), "set", "missing")
        )
    checks.append(
        _format_check(
            "env QPORTER_TESTNET_REMOTE",
            os.getenv("QPORTER_TESTNET_REMOTE", "").lower() in {"1", "true", "yes"},
            "enabled",
            "disabled",
        )
    )
    checks.append(
        f"testnet base url: {os.getenv('QPORTER_TESTNET_BASE_URL', 'https://demo-fapi.binance.com')}"
    )
    checks.append(
        _format_check(
            "env QPORTER_LIVE_REMOTE",
            os.getenv("QPORTER_LIVE_REMOTE", "").lower() in {"1", "true", "yes"},
            "enabled",
            "disabled",
        )
    )
    checks.append(
        f"live base url: {os.getenv('QPORTER_LIVE_BASE_URL', 'https://fapi.binance.com')}"
    )

    try:
        config = resolve_strategy_config(config_dir, "sma_cross", RuntimeMode.BACKTEST)
        checks.append(
            (f"config load sma_cross: ok ({config.symbol} {config.timeframe})")
        )
    except Exception as exc:  # pragma: no cover - defensive path
        checks.append((f"config load sma_cross: failed ({exc})"))

    try:
        optimize = load_optimize_config(config_dir, "sma_cross")
        checks.append(
            f"optimize config sma_cross: ok ({optimize.default_method}, {len(optimize.timeframes)} timeframes)"
        )
    except Exception as exc:  # pragma: no cover - defensive path
        checks.append(f"optimize config sma_cross: failed ({exc})")

    manifests = scan_strategy_configs(config_dir)
    checks.append(
        _format_check(
            "strategy registry",
            len(manifests) > 0,
            f"ok ({len(manifests)} strategies)",
            "empty",
        )
    )

    for relative_path in [
        "data/raw",
        "data/curated",
        "data/cache",
        "artifacts/backtests",
        "logs/app",
    ]:
        checks.append(
            _format_check(
                f"directory {relative_path}",
                (root_dir / relative_path).exists(),
                "present",
                "missing",
            )
        )
    checks.append(
        _format_check(
            "directory artifacts/optimizations",
            optimize_artifact_dir.exists(),
            "present",
            "missing",
        )
    )
    latest_backtest_artifact = find_latest_artifact(backtest_artifact_dir)
    checks.append(
        (
            "latest backtest artifact: "
            f"{latest_backtest_artifact.name if latest_backtest_artifact is not None else 'none'}"
        )
    )
    latest_optimize_artifact = find_latest_artifact(optimize_artifact_dir)
    checks.append(
        (
            "latest optimize artifact: "
            f"{latest_optimize_artifact.name if latest_optimize_artifact is not None else 'none'}"
        )
    )
    checks.append(
        _format_check(
            "execution state file",
            (root_dir / "state" / "execution_state.json").exists(),
            "present",
            "missing",
        )
    )
    checks.append(
        f"execution last_reconciled_at: {execution_state.last_reconciled_at or 'never'}"
    )
    checks.append(
        f"execution last_healthcheck_at: {execution_state.last_healthcheck_at or 'never'}"
    )
    checks.append(
        f"execution reconcile status: {execution_state.details.get('reconcile_status', 'unknown')}"
    )
    checks.append(
        "execution reconcile divergences: "
        f"{len(execution_state.details.get('reconcile_divergences', []))}"
    )
    checks.append(f"testnet service health: {testnet_service['health']}")
    checks.append(f"testnet service run_id: {testnet_service['run_id']}")
    checks.append(f"testnet service last_seen_at: {testnet_service['last_seen_at']}")
    checks.append(f"testnet service last_error: {testnet_service['last_error']}")
    checks.append(f"live service health: {live_service['health']}")
    checks.append(f"live service run_id: {live_service['run_id']}")
    checks.append(f"live service last_seen_at: {live_service['last_seen_at']}")
    checks.append(f"live service last_error: {live_service['last_error']}")
    checks.append(
        f"live daily pnl date: {execution_state.details.get('live_daily_pnl_date', 'none')}"
    )
    checks.append(
        f"live daily pnl pct: {execution_state.details.get('live_daily_realized_pnl', 0)}"
    )
    checks.append(f"telegram gateway health: {telegram_gateway['health']}")
    checks.append(f"telegram gateway run_id: {telegram_gateway['run_id']}")
    checks.append(
        f"telegram gateway last_fetch_at: {telegram_gateway['last_fetch_at']}"
    )
    checks.append(
        f"telegram gateway last_fetch_error: {telegram_gateway['last_fetch_error']}"
    )

    checks.append(_run_backtest_smoke(config_dir))
    return checks


def _format_check(
    name: str, passed: bool, ok_value: str, fail_value: str
) -> tuple[str, str]:
    return f"{name}: {ok_value if passed else fail_value}"


def _run_backtest_smoke(config_dir: Path) -> str:
    try:
        config = resolve_strategy_config(config_dir, "sma_cross", RuntimeMode.BACKTEST)
        engine = BacktestEngine(
            broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
        )
        data = pd.DataFrame(
            [
                {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
                {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            ],
            index=pd.date_range("2024-01-01", periods=2, freq="h", tz="UTC"),
        )
        result = engine.run(_DoctorSmokeStrategy(), data, config, warmup_bars=0)
        return f"local backtest smoke: ok ({result.bars_processed} bars, {len(result.fills)} fills)"
    except Exception as exc:  # pragma: no cover - defensive path
        return f"local backtest smoke: failed ({exc})"

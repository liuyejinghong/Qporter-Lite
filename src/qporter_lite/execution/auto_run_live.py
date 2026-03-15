from __future__ import annotations

import json
from importlib import import_module
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from qporter_lite.config.resolver import resolve_strategy_config
from qporter_lite.core.enums import RuntimeMode
from qporter_lite.core.models import (
    AccountSnapshot,
    PositionSnapshot,
    generate_run_id,
)
from qporter_lite.data.ingestion import load_market_data_csv, write_market_data_csv
from qporter_lite.data.resample import resample_ohlcv, validate_ohlcv
from qporter_lite.execution.reconciler import (
    load_daily_pnl,
    load_execution_state,
    update_daily_pnl,
    update_execution_state_details,
)
from qporter_lite.logging.audit import AuditLogger
from qporter_lite.strategy import build_strategy
from qporter_lite.strategy.base import StrategyBase

BinanceLiveExecutor = Any
LiveExecutionResult = Any
LiveStatusSnapshot = Any


@dataclass(slots=True)
class LiveAutoRunResult:
    run_id: str
    strategy_id: str
    symbol: str
    timeframe: str
    dry_run: bool
    live_confirmed: bool
    snapshot_source: str
    bars_used: int
    signal_count: int
    intent_count: int
    accepted_order_count: int
    blocked_order_count: int
    duplicate_signal_blocked: bool = False
    safety_reasons: list[str] = field(default_factory=list)
    signal_reasons: list[str] = field(default_factory=list)
    execution_messages: list[str] = field(default_factory=list)
    report_path: Path | None = None


def run_live_strategy_once(
    *,
    root_dir: Path,
    config_dir: Path,
    data_dir: Path,
    state_dir: Path,
    strategy_id: str,
    symbol: str | None = None,
    timeframe: str | None = None,
    lookback_bars: int = 300,
    live_confirmed: bool = False,
    max_daily_loss_pct: float = 0.05,
    executor: BinanceLiveExecutor | None = None,
    strategy: StrategyBase | None = None,
) -> LiveAutoRunResult:
    run_id = generate_run_id("live")
    audit = AuditLogger(root_dir / "logs" / "audit")
    config = resolve_strategy_config(config_dir, strategy_id, RuntimeMode.LIVE)
    config.symbol = symbol or config.symbol
    config.timeframe = timeframe or config.timeframe
    strategy_instance = strategy or build_strategy(strategy_id, config)
    market_data = _load_or_build_timeframe_frame(
        data_dir=data_dir,
        symbol=config.symbol,
        timeframe=config.timeframe,
    )
    errors = validate_ohlcv(market_data, config.timeframe)
    if errors:
        raise ValueError(f"Data validation failed: {', '.join(errors)}")

    bars_required = max(int(lookback_bars), strategy_instance.warmup_bars + 2)
    window = market_data.tail(bars_required).copy()
    window.attrs["symbol"] = config.symbol

    if executor is None:
        live_module = import_module("qporter_lite.execution.live")
        executor_instance = live_module.BinanceLiveExecutor(
            read_only=not live_confirmed
        )
    else:
        executor_instance = executor
    snapshot = executor_instance.get_status_snapshot(config.symbol)
    account = _to_account_snapshot(snapshot)
    position = _to_position_snapshot(snapshot)

    audit.record(
        run_id=run_id,
        mode=RuntimeMode.LIVE.value,
        strategy_id=strategy_id,
        symbol=config.symbol,
        event_type="live_auto_run",
        message="started one-shot live strategy run",
        payload={
            "timeframe": config.timeframe,
            "dry_run": executor_instance.read_only,
            "live_confirmed": live_confirmed,
            "bars_used": len(window),
            "snapshot_source": snapshot.snapshot_source,
        },
    )

    signals = strategy_instance.on_bar(window, position, account)
    intents = strategy_instance.build_order_intents(signals, config)
    signal_reasons = [signal.reason for signal in signals]
    signal_fingerprint = _build_signal_fingerprint(window, signals)
    audit.record(
        run_id=run_id,
        mode=RuntimeMode.LIVE.value,
        strategy_id=strategy_id,
        symbol=config.symbol,
        event_type="live_auto_signals_generated",
        message=f"generated {len(signals)} signals and {len(intents)} intents",
        payload={"signal_reasons": signal_reasons},
    )

    safety_reasons: list[str] = []
    state = load_execution_state(state_dir)
    automation_key = f"{strategy_id}:{config.symbol}:{config.timeframe}"
    if intents and _is_duplicate_automated_signal(
        state, automation_key, signal_fingerprint
    ):
        safety_reasons.append("duplicate_automated_signal")

    daily_pnl_pct, _daily_starting_equity = load_daily_pnl(state_dir)
    execution_results: list[LiveExecutionResult] = []
    if not safety_reasons:
        for intent in intents:
            result = executor_instance.submit_order_intent(
                intent,
                live_confirmed=live_confirmed,
                emergency_stop=state.emergency_stop,
                daily_pnl_pct=daily_pnl_pct,
                max_daily_loss_pct=max_daily_loss_pct,
            )
            execution_results.append(result)
            audit.record(
                run_id=run_id,
                mode=RuntimeMode.LIVE.value,
                strategy_id=strategy_id,
                symbol=config.symbol,
                event_type=(
                    "live_auto_order_submitted"
                    if result.accepted
                    else "live_auto_order_blocked"
                ),
                level="INFO" if result.accepted else "WARNING",
                message=result.message,
                payload={
                    "side": intent.side.value,
                    "order_type": intent.order_type.value,
                    "quantity": intent.quantity,
                    "accepted": result.accepted,
                    "live_confirmed": live_confirmed,
                },
            )
    else:
        audit.record(
            run_id=run_id,
            mode=RuntimeMode.LIVE.value,
            strategy_id=strategy_id,
            symbol=config.symbol,
            event_type="live_auto_run_blocked",
            level="WARNING",
            message="automatic live run blocked by safety checks",
            payload={"safety_reasons": safety_reasons},
        )

    result = LiveAutoRunResult(
        run_id=run_id,
        strategy_id=strategy_id,
        symbol=config.symbol,
        timeframe=config.timeframe,
        dry_run=executor_instance.read_only,
        live_confirmed=live_confirmed,
        snapshot_source=snapshot.snapshot_source,
        bars_used=len(window),
        signal_count=len(signals),
        intent_count=len(intents),
        accepted_order_count=sum(1 for item in execution_results if item.accepted),
        blocked_order_count=(len(intents) if safety_reasons else 0)
        + sum(1 for item in execution_results if not item.accepted),
        duplicate_signal_blocked="duplicate_automated_signal" in safety_reasons,
        safety_reasons=safety_reasons,
        signal_reasons=signal_reasons,
        execution_messages=[item.message for item in execution_results]
        or (["blocked by safety checks"] if safety_reasons else []),
    )
    result.report_path = write_live_run_report(root_dir / "artifacts" / "runs", result)

    current_equity = snapshot.account.equity if snapshot.account is not None else 0.0
    update_daily_pnl(
        state_dir,
        current_equity=current_equity,
        realized_pnl_delta=0.0,
    )

    update_execution_state_details(
        state_dir,
        {
            "last_live_run_id": run_id,
            "last_live_strategy_id": strategy_id,
            "last_live_symbol": config.symbol,
            "last_live_timeframe": config.timeframe,
            "last_live_signal_fingerprint": signal_fingerprint,
            "last_live_signal_count": len(signals),
            "last_live_intent_count": len(intents),
            "last_live_accepted_order_count": result.accepted_order_count,
            "last_live_blocked_order_count": result.blocked_order_count,
            "last_live_snapshot_source": snapshot.snapshot_source,
            "last_live_dry_run": executor_instance.read_only,
            "last_live_confirmed": live_confirmed,
            "last_live_safety_reasons": list(safety_reasons),
            "auto_live_runs": {
                **dict(state.details.get("auto_live_runs", {})),
                automation_key: {
                    "signal_fingerprint": signal_fingerprint,
                    "run_id": run_id,
                    "blocked": bool(safety_reasons),
                },
            },
        },
    )
    audit.record(
        run_id=run_id,
        mode=RuntimeMode.LIVE.value,
        strategy_id=strategy_id,
        symbol=config.symbol,
        event_type="live_auto_run_completed",
        message="completed one-shot live strategy run",
        payload={
            "report_path": str(result.report_path.relative_to(root_dir)),
            "signal_count": result.signal_count,
            "intent_count": result.intent_count,
            "accepted_order_count": result.accepted_order_count,
            "blocked_order_count": result.blocked_order_count,
        },
    )
    return result


def write_live_run_report(output_dir: Path, result: LiveAutoRunResult) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / f"{result.run_id}.json"
    payload = {
        **asdict(result),
        "report_path": None,
    }
    report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary_path = output_dir / f"{result.run_id}.summary.txt"
    summary_path.write_text(render_live_run_summary(result), encoding="utf-8")
    return report_path


def render_live_run_summary(result: LiveAutoRunResult) -> str:
    lines = [
        "Live 自动执行摘要",
        f"run_id: {result.run_id}",
        f"strategy_id: {result.strategy_id}",
        f"symbol: {result.symbol}",
        f"timeframe: {result.timeframe}",
        f"dry_run: {'on' if result.dry_run else 'off'}",
        f"live_confirmed: {'on' if result.live_confirmed else 'off'}",
        f"snapshot_source: {result.snapshot_source}",
        f"bars_used: {result.bars_used}",
        f"signal_count: {result.signal_count}",
        f"intent_count: {result.intent_count}",
        f"accepted_order_count: {result.accepted_order_count}",
        f"blocked_order_count: {result.blocked_order_count}",
    ]
    lines.append(
        f"duplicate_signal_blocked: {'yes' if result.duplicate_signal_blocked else 'no'}"
    )
    if result.signal_reasons:
        lines.append(f"signal_reasons: {', '.join(result.signal_reasons)}")
    if result.safety_reasons:
        lines.append(f"safety_reasons: {', '.join(result.safety_reasons)}")
    if result.execution_messages:
        lines.append(f"execution_messages: {' | '.join(result.execution_messages)}")
    if result.report_path is not None:
        lines.append(f"report_file: {result.report_path}")
    return "\n".join(lines)


def _load_or_build_timeframe_frame(
    *, data_dir: Path, symbol: str, timeframe: str
) -> pd.DataFrame:
    target = data_dir / "raw" / "binance_usdm" / symbol / f"{timeframe}.csv"
    if target.exists():
        return load_market_data_csv(
            data_dir, source="binance_usdm", symbol=symbol, timeframe=timeframe
        )
    base_frame = load_market_data_csv(
        data_dir, source="binance_usdm", symbol=symbol, timeframe="15m"
    )
    derived = resample_ohlcv(base_frame, timeframe)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol=symbol,
        timeframe=timeframe,
        frame=derived,
    )
    return derived


def _to_account_snapshot(snapshot: LiveStatusSnapshot) -> AccountSnapshot | None:
    if snapshot.account is None:
        return None
    return AccountSnapshot(
        balance=snapshot.account.balance,
        equity=snapshot.account.equity,
        leverage=None,
    )


def _to_position_snapshot(snapshot: LiveStatusSnapshot) -> PositionSnapshot | None:
    if not snapshot.positions:
        return None
    position = snapshot.positions[0]
    return PositionSnapshot(
        symbol=position.symbol,
        side=position.side,
        quantity=position.quantity,
        entry_price=position.entry_price,
    )


def _build_signal_fingerprint(window: pd.DataFrame, signals: list[Any]) -> str:
    last_timestamp = str(window.index[-1]) if not window.empty else "none"
    parts = [last_timestamp]
    for signal in signals:
        parts.append(f"{signal.side.value}:{signal.reason}")
    return "|".join(parts)


def _is_duplicate_automated_signal(
    state: Any, automation_key: str, signal_fingerprint: str
) -> bool:
    auto_runs = state.details.get("auto_live_runs", {})
    if not isinstance(auto_runs, dict):
        return False
    previous = auto_runs.get(automation_key, {})
    if not isinstance(previous, dict):
        return False
    return previous.get("signal_fingerprint") == signal_fingerprint

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd

from qporter_lite.core.enums import RuntimeMode
from qporter_lite.core.models import generate_run_id
from qporter_lite.data.ingestion import (
    fetch_binance_futures_klines,
    load_market_data_csv,
    write_market_data_csv,
)
from qporter_lite.execution.auto_run import (
    TestnetAutoRunResult,
    render_testnet_run_summary,
    run_testnet_strategy_once,
)
from qporter_lite.execution.auto_run_live import (
    LiveAutoRunResult,
    render_live_run_summary,
    run_live_strategy_once,
)
from qporter_lite.execution.reconciler import (
    load_execution_state,
    update_execution_state_details,
)
from qporter_lite.logging.audit import AuditLogger
from qporter_lite.logging.setup import JsonLineLogger, LogEvent
from qporter_lite.services.notifier import TelegramNotifier
from qporter_lite.services.runtime_status import (
    assess_runtime_health,
    iso_now,
    stale_after_seconds,
)


@dataclass(slots=True)
class TestnetServiceResult:
    run_id: str
    cycle_count: int
    executed_cycle_count: int
    skipped_cycle_count: int
    blocked_cycle_count: int
    child_run_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class LiveServiceResult:
    run_id: str
    cycle_count: int
    executed_cycle_count: int
    skipped_cycle_count: int
    blocked_cycle_count: int
    child_run_ids: list[str] = field(default_factory=list)


def serve_testnet_strategy(
    *,
    root_dir: Path,
    config_dir: Path,
    data_dir: Path,
    state_dir: Path,
    strategy_id: str,
    symbol: str,
    timeframe: str,
    lookback_bars: int,
    poll_seconds: int,
    dry_run: bool,
    notify: bool,
    max_cycles: int | None = None,
    fetch_fn: Callable[..., pd.DataFrame] = fetch_binance_futures_klines,
    sleep_fn: Callable[[float], None] = time.sleep,
    run_once_fn: Callable[..., TestnetAutoRunResult] = run_testnet_strategy_once,
) -> TestnetServiceResult:
    service_run_id = generate_run_id("testnet_service")
    audit = AuditLogger(root_dir / "logs" / "audit")
    execution_logger = JsonLineLogger(root_dir / "logs" / "execution", "execution")
    notifier = TelegramNotifier()
    executed_cycle_count = 0
    skipped_cycle_count = 0
    blocked_cycle_count = 0
    child_run_ids: list[str] = []
    cycle_count = 0
    max_loop = max_cycles if max_cycles is not None and max_cycles > 0 else None
    state_key = f"service_last_processed_bar:{strategy_id}:{symbol}:{timeframe}"
    service_stale_after = stale_after_seconds(poll_seconds)

    update_execution_state_details(
        state_dir,
        {
            "testnet_service_status": "running",
            "testnet_service_run_id": service_run_id,
            "testnet_service_strategy_id": strategy_id,
            "testnet_service_symbol": symbol,
            "testnet_service_timeframe": timeframe,
            "testnet_service_poll_seconds": poll_seconds,
            "testnet_service_stale_after_seconds": service_stale_after,
            "testnet_service_last_seen_at": iso_now(),
            "testnet_service_last_error": None,
            "testnet_service_blocked_cycle_count": blocked_cycle_count,
        },
    )

    while max_loop is None or cycle_count < max_loop:
        cycle_count += 1
        cycle_seen_at = iso_now()
        try:
            frame = refresh_market_data(
                data_dir=data_dir, symbol=symbol, timeframe=timeframe, fetch_fn=fetch_fn
            )
        except Exception as exc:
            update_execution_state_details(
                state_dir,
                {
                    "testnet_service_status": "degraded",
                    "testnet_service_run_id": service_run_id,
                    "testnet_service_last_seen_at": cycle_seen_at,
                    "testnet_service_last_cycle_at": cycle_seen_at,
                    "testnet_service_last_error": str(exc),
                    "testnet_service_cycle_count": cycle_count,
                    "testnet_service_blocked_cycle_count": blocked_cycle_count,
                },
            )
            raise
        latest_bar = str(frame.index.max()) if not frame.empty else "none"
        state = load_execution_state(state_dir)
        previous_bar = str(state.details.get(state_key, "none"))
        update_execution_state_details(
            state_dir,
            {
                "testnet_service_status": "running",
                "testnet_service_run_id": service_run_id,
                "testnet_service_last_seen_at": cycle_seen_at,
                "testnet_service_last_cycle_at": cycle_seen_at,
                "testnet_service_cycle_count": cycle_count,
                "testnet_service_latest_bar": latest_bar,
                "testnet_service_previous_bar": previous_bar,
                "testnet_service_last_error": None,
            },
        )

        execution_logger.write(
            LogEvent.create(
                level="INFO",
                event_type="testnet_service_cycle",
                run_id=service_run_id,
                mode=RuntimeMode.TESTNET.value,
                strategy_id=strategy_id,
                symbol=symbol,
                message="testnet service cycle started",
                payload={
                    "cycle": cycle_count,
                    "latest_bar": latest_bar,
                    "previous_bar": previous_bar,
                    "dry_run": dry_run,
                },
            )
        )

        if latest_bar == previous_bar:
            skipped_cycle_count += 1
            update_execution_state_details(
                state_dir,
                {
                    "testnet_service_status": "ok",
                    "testnet_service_run_id": service_run_id,
                    "testnet_service_last_seen_at": cycle_seen_at,
                    "testnet_service_last_cycle_at": cycle_seen_at,
                    "testnet_service_skipped_cycle_count": skipped_cycle_count,
                    "testnet_service_executed_cycle_count": executed_cycle_count,
                    "testnet_service_blocked_cycle_count": blocked_cycle_count,
                    "testnet_service_last_error": None,
                },
            )
            execution_logger.write(
                LogEvent.create(
                    level="INFO",
                    event_type="testnet_service_no_new_bar",
                    run_id=service_run_id,
                    mode=RuntimeMode.TESTNET.value,
                    strategy_id=strategy_id,
                    symbol=symbol,
                    message="skipped cycle because no new bar was available",
                    payload={"cycle": cycle_count, "latest_bar": latest_bar},
                )
            )
        else:
            result = run_once_fn(
                root_dir=root_dir,
                config_dir=config_dir,
                data_dir=data_dir,
                state_dir=state_dir,
                strategy_id=strategy_id,
                symbol=symbol,
                timeframe=timeframe,
                lookback_bars=lookback_bars,
                dry_run=dry_run,
            )
            child_run_ids.append(result.run_id)
            executed_cycle_count += 1
            if result.safety_reasons:
                blocked_cycle_count += 1
            update_execution_state_details(
                state_dir,
                {
                    state_key: latest_bar,
                    "last_testnet_service_run_id": service_run_id,
                    "last_testnet_service_cycle": cycle_count,
                    "testnet_service_status": "degraded"
                    if result.safety_reasons
                    else "ok",
                    "testnet_service_run_id": service_run_id,
                    "testnet_service_last_seen_at": cycle_seen_at,
                    "testnet_service_last_cycle_at": cycle_seen_at,
                    "testnet_service_last_executed_at": cycle_seen_at,
                    "testnet_service_cycle_count": cycle_count,
                    "testnet_service_executed_cycle_count": executed_cycle_count,
                    "testnet_service_skipped_cycle_count": skipped_cycle_count,
                    "testnet_service_blocked_cycle_count": blocked_cycle_count,
                    "testnet_service_last_child_run_id": result.run_id,
                    "testnet_service_last_error": (
                        "; ".join(result.safety_reasons)
                        if result.safety_reasons
                        else None
                    ),
                },
            )
            audit.record(
                run_id=service_run_id,
                mode=RuntimeMode.TESTNET.value,
                strategy_id=strategy_id,
                symbol=symbol,
                event_type="testnet_service_executed",
                level="WARNING" if result.safety_reasons else "INFO",
                message="executed automated testnet service cycle",
                payload={
                    "cycle": cycle_count,
                    "child_run_id": result.run_id,
                    "latest_bar": latest_bar,
                    "blocked": bool(result.safety_reasons),
                },
            )
            if notify and result.safety_reasons:
                notification = notifier.send(
                    render_testnet_run_summary(result), dry_run=False
                )
                execution_logger.write(
                    LogEvent.create(
                        level="INFO" if notification.ok else "WARNING",
                        event_type="testnet_service_notification",
                        run_id=service_run_id,
                        mode=RuntimeMode.TESTNET.value,
                        strategy_id=strategy_id,
                        symbol=symbol,
                        message=notification.message,
                        payload={
                            "cycle": cycle_count,
                            "blocked": True,
                            "ok": notification.ok,
                        },
                    )
                )
        if max_loop is not None and cycle_count >= max_loop:
            break
        if poll_seconds > 0:
            sleep_fn(poll_seconds)

    result = TestnetServiceResult(
        run_id=service_run_id,
        cycle_count=cycle_count,
        executed_cycle_count=executed_cycle_count,
        skipped_cycle_count=skipped_cycle_count,
        blocked_cycle_count=blocked_cycle_count,
        child_run_ids=child_run_ids,
    )
    update_execution_state_details(
        state_dir,
        {
            "testnet_service_status": "degraded" if blocked_cycle_count else "ok",
            "testnet_service_run_id": service_run_id,
            "testnet_service_last_seen_at": iso_now(),
            "testnet_service_cycle_count": cycle_count,
            "testnet_service_executed_cycle_count": executed_cycle_count,
            "testnet_service_skipped_cycle_count": skipped_cycle_count,
            "testnet_service_blocked_cycle_count": blocked_cycle_count,
            "testnet_service_last_error": None
            if blocked_cycle_count == 0
            else "safety_reasons_present",
        },
    )
    execution_logger.write(
        LogEvent.create(
            level="INFO",
            event_type="testnet_service_completed",
            run_id=service_run_id,
            mode=RuntimeMode.TESTNET.value,
            strategy_id=strategy_id,
            symbol=symbol,
            message="completed automated testnet service run",
            payload={
                "cycle_count": cycle_count,
                "executed_cycle_count": executed_cycle_count,
                "skipped_cycle_count": skipped_cycle_count,
                "blocked_cycle_count": blocked_cycle_count,
            },
        )
    )
    return result


def render_testnet_service_summary(result: TestnetServiceResult) -> str:
    health = assess_runtime_health(
        last_seen_at=iso_now(),
        stale_after=None,
        degraded=result.blocked_cycle_count > 0,
    )
    lines = [
        "Testnet 常驻执行摘要",
        f"run_id: {result.run_id}",
        f"service_health: {health}",
        f"cycle_count: {result.cycle_count}",
        f"executed_cycle_count: {result.executed_cycle_count}",
        f"skipped_cycle_count: {result.skipped_cycle_count}",
        f"blocked_cycle_count: {result.blocked_cycle_count}",
    ]
    if result.child_run_ids:
        lines.append(f"child_run_ids: {', '.join(result.child_run_ids)}")
    return "\n".join(lines)


def serve_live_strategy(
    *,
    root_dir: Path,
    config_dir: Path,
    data_dir: Path,
    state_dir: Path,
    strategy_id: str,
    symbol: str,
    timeframe: str,
    lookback_bars: int,
    poll_seconds: int,
    live_confirmed: bool,
    max_daily_loss_pct: float,
    notify: bool,
    max_cycles: int | None = None,
    fetch_fn: Callable[..., pd.DataFrame] = fetch_binance_futures_klines,
    sleep_fn: Callable[[float], None] = time.sleep,
    run_once_fn: Callable[..., LiveAutoRunResult] | None = None,
) -> LiveServiceResult:
    service_run_id = generate_run_id("live_service")
    audit = AuditLogger(root_dir / "logs" / "audit")
    execution_logger = JsonLineLogger(root_dir / "logs" / "execution", "execution")
    notifier = TelegramNotifier()
    executed_cycle_count = 0
    skipped_cycle_count = 0
    blocked_cycle_count = 0
    child_run_ids: list[str] = []
    cycle_count = 0
    max_loop = max_cycles if max_cycles is not None and max_cycles > 0 else None
    state_key = f"service_last_processed_bar:{strategy_id}:{symbol}:{timeframe}"
    service_stale_after = stale_after_seconds(poll_seconds)
    run_once_callable = run_once_fn or run_live_strategy_once

    update_execution_state_details(
        state_dir,
        {
            "live_service_status": "running",
            "live_service_run_id": service_run_id,
            "live_service_strategy_id": strategy_id,
            "live_service_symbol": symbol,
            "live_service_timeframe": timeframe,
            "live_service_poll_seconds": poll_seconds,
            "live_service_stale_after_seconds": service_stale_after,
            "live_service_last_seen_at": iso_now(),
            "live_service_last_error": None,
            "live_service_blocked_cycle_count": blocked_cycle_count,
        },
    )

    while max_loop is None or cycle_count < max_loop:
        cycle_count += 1
        cycle_seen_at = iso_now()
        try:
            frame = refresh_market_data(
                data_dir=data_dir,
                symbol=symbol,
                timeframe=timeframe,
                fetch_fn=fetch_fn,
            )
        except Exception as exc:
            update_execution_state_details(
                state_dir,
                {
                    "live_service_status": "degraded",
                    "live_service_run_id": service_run_id,
                    "live_service_last_seen_at": cycle_seen_at,
                    "live_service_last_cycle_at": cycle_seen_at,
                    "live_service_last_error": str(exc),
                    "live_service_cycle_count": cycle_count,
                    "live_service_blocked_cycle_count": blocked_cycle_count,
                },
            )
            raise
        latest_bar = str(frame.index.max()) if not frame.empty else "none"
        state = load_execution_state(state_dir)
        previous_bar = str(state.details.get(state_key, "none"))
        update_execution_state_details(
            state_dir,
            {
                "live_service_status": "running",
                "live_service_run_id": service_run_id,
                "live_service_last_seen_at": cycle_seen_at,
                "live_service_last_cycle_at": cycle_seen_at,
                "live_service_cycle_count": cycle_count,
                "live_service_latest_bar": latest_bar,
                "live_service_previous_bar": previous_bar,
                "live_service_last_error": None,
            },
        )

        execution_logger.write(
            LogEvent.create(
                level="INFO",
                event_type="live_service_cycle",
                run_id=service_run_id,
                mode=RuntimeMode.LIVE.value,
                strategy_id=strategy_id,
                symbol=symbol,
                message="live service cycle started",
                payload={
                    "cycle": cycle_count,
                    "latest_bar": latest_bar,
                    "previous_bar": previous_bar,
                    "live_confirmed": live_confirmed,
                    "max_daily_loss_pct": max_daily_loss_pct,
                },
            )
        )

        if latest_bar == previous_bar:
            skipped_cycle_count += 1
            update_execution_state_details(
                state_dir,
                {
                    "live_service_status": "ok",
                    "live_service_run_id": service_run_id,
                    "live_service_last_seen_at": cycle_seen_at,
                    "live_service_last_cycle_at": cycle_seen_at,
                    "live_service_skipped_cycle_count": skipped_cycle_count,
                    "live_service_executed_cycle_count": executed_cycle_count,
                    "live_service_blocked_cycle_count": blocked_cycle_count,
                    "live_service_last_error": None,
                },
            )
            execution_logger.write(
                LogEvent.create(
                    level="INFO",
                    event_type="live_service_no_new_bar",
                    run_id=service_run_id,
                    mode=RuntimeMode.LIVE.value,
                    strategy_id=strategy_id,
                    symbol=symbol,
                    message="skipped cycle because no new bar was available",
                    payload={"cycle": cycle_count, "latest_bar": latest_bar},
                )
            )
        else:
            result = run_once_callable(
                root_dir=root_dir,
                config_dir=config_dir,
                data_dir=data_dir,
                state_dir=state_dir,
                strategy_id=strategy_id,
                symbol=symbol,
                timeframe=timeframe,
                lookback_bars=lookback_bars,
                live_confirmed=live_confirmed,
                max_daily_loss_pct=max_daily_loss_pct,
            )
            child_run_ids.append(result.run_id)
            executed_cycle_count += 1
            if result.safety_reasons:
                blocked_cycle_count += 1
            update_execution_state_details(
                state_dir,
                {
                    state_key: latest_bar,
                    "last_live_service_run_id": service_run_id,
                    "last_live_service_cycle": cycle_count,
                    "live_service_status": "degraded"
                    if result.safety_reasons
                    else "ok",
                    "live_service_run_id": service_run_id,
                    "live_service_last_seen_at": cycle_seen_at,
                    "live_service_last_cycle_at": cycle_seen_at,
                    "live_service_last_executed_at": cycle_seen_at,
                    "live_service_cycle_count": cycle_count,
                    "live_service_executed_cycle_count": executed_cycle_count,
                    "live_service_skipped_cycle_count": skipped_cycle_count,
                    "live_service_blocked_cycle_count": blocked_cycle_count,
                    "live_service_last_child_run_id": result.run_id,
                    "live_service_last_error": (
                        "; ".join(result.safety_reasons)
                        if result.safety_reasons
                        else None
                    ),
                },
            )
            audit.record(
                run_id=service_run_id,
                mode=RuntimeMode.LIVE.value,
                strategy_id=strategy_id,
                symbol=symbol,
                event_type="live_service_executed",
                level="WARNING" if result.safety_reasons else "INFO",
                message="executed automated live service cycle",
                payload={
                    "cycle": cycle_count,
                    "child_run_id": result.run_id,
                    "latest_bar": latest_bar,
                    "blocked": bool(result.safety_reasons),
                },
            )
            if notify and result.safety_reasons:
                notification = notifier.send(
                    render_live_run_summary(result),
                    dry_run=False,
                )
                execution_logger.write(
                    LogEvent.create(
                        level="INFO" if notification.ok else "WARNING",
                        event_type="live_service_notification",
                        run_id=service_run_id,
                        mode=RuntimeMode.LIVE.value,
                        strategy_id=strategy_id,
                        symbol=symbol,
                        message=notification.message,
                        payload={
                            "cycle": cycle_count,
                            "blocked": True,
                            "ok": notification.ok,
                        },
                    )
                )
        if max_loop is not None and cycle_count >= max_loop:
            break
        if poll_seconds > 0:
            sleep_fn(poll_seconds)

    result = LiveServiceResult(
        run_id=service_run_id,
        cycle_count=cycle_count,
        executed_cycle_count=executed_cycle_count,
        skipped_cycle_count=skipped_cycle_count,
        blocked_cycle_count=blocked_cycle_count,
        child_run_ids=child_run_ids,
    )
    update_execution_state_details(
        state_dir,
        {
            "live_service_status": "degraded" if blocked_cycle_count else "ok",
            "live_service_run_id": service_run_id,
            "live_service_last_seen_at": iso_now(),
            "live_service_cycle_count": cycle_count,
            "live_service_executed_cycle_count": executed_cycle_count,
            "live_service_skipped_cycle_count": skipped_cycle_count,
            "live_service_blocked_cycle_count": blocked_cycle_count,
            "live_service_last_error": (
                None if blocked_cycle_count == 0 else "safety_reasons_present"
            ),
        },
    )
    execution_logger.write(
        LogEvent.create(
            level="INFO",
            event_type="live_service_completed",
            run_id=service_run_id,
            mode=RuntimeMode.LIVE.value,
            strategy_id=strategy_id,
            symbol=symbol,
            message="completed automated live service run",
            payload={
                "cycle_count": cycle_count,
                "executed_cycle_count": executed_cycle_count,
                "skipped_cycle_count": skipped_cycle_count,
                "blocked_cycle_count": blocked_cycle_count,
            },
        )
    )
    return result


def render_live_service_summary(result: LiveServiceResult) -> str:
    health = assess_runtime_health(
        last_seen_at=iso_now(),
        stale_after=None,
        degraded=result.blocked_cycle_count > 0,
    )
    lines = [
        "Live 常驻执行摘要",
        f"run_id: {result.run_id}",
        f"service_health: {health}",
        f"cycle_count: {result.cycle_count}",
        f"executed_cycle_count: {result.executed_cycle_count}",
        f"skipped_cycle_count: {result.skipped_cycle_count}",
        f"blocked_cycle_count: {result.blocked_cycle_count}",
    ]
    if result.child_run_ids:
        lines.append(f"child_run_ids: {', '.join(result.child_run_ids)}")
    return "\n".join(lines)


def refresh_market_data(
    *,
    data_dir: Path,
    symbol: str,
    timeframe: str,
    fetch_fn: Callable[..., pd.DataFrame] = fetch_binance_futures_klines,
) -> pd.DataFrame:
    try:
        existing = load_market_data_csv(
            data_dir, source="binance_usdm", symbol=symbol, timeframe=timeframe
        )
    except FileNotFoundError:
        existing = pd.DataFrame(
            columns=["open", "high", "low", "close", "volume", "close_time"]
        )
    fresh = fetch_fn(symbol=symbol, interval=timeframe, limit=500)
    if existing.empty:
        combined = fresh.copy()
    elif fresh.empty:
        combined = existing.copy()
    else:
        combined = pd.concat([existing, fresh]).sort_index()
    if not combined.empty:
        combined = combined[~combined.index.duplicated(keep="last")]
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol=symbol,
        timeframe=timeframe,
        frame=combined,
    )
    return combined

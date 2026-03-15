from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.metrics import calculate_summary
from qporter_lite.backtest.report import render_backtest_summary_text, write_report
from qporter_lite.config.resolver import load_optimize_config, resolve_strategy_config
from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide
from qporter_lite.core.models import OrderIntent, generate_run_id
from qporter_lite.data.catalog import load_catalog, summarize_catalog
from qporter_lite.data.ingestion import (
    fetch_binance_futures_klines,
    fetch_binance_futures_klines_range,
    load_market_data_csv,
    write_market_data_csv,
)
from qporter_lite.data.resample import analyze_ohlcv, resample_ohlcv, validate_ohlcv
from qporter_lite.execution.reconciler import (
    build_testnet_reconcile_report,
    emergency_stop,
    has_active_reconcile_divergence,
    load_execution_state,
    mark_healthcheck,
    reconcile_testnet_snapshot,
    reconcile_execution_state,
)
from qporter_lite.execution.emergency import (
    ManualOrderSafetyRequest,
    evaluate_manual_order_safety,
)
from qporter_lite.execution.auto_run import (
    TestnetAutoLoopResult,
    render_testnet_loop_summary,
    render_testnet_run_summary,
    run_testnet_strategy_once,
    write_testnet_loop_report,
)
from qporter_lite.execution.auto_run_live import (
    LiveAutoRunResult,
    render_live_run_summary,
    run_live_strategy_once,
)
from qporter_lite.execution.live import BinanceLiveExecutor
from qporter_lite.execution.service_runner import (
    LiveServiceResult,
    render_live_service_summary,
    render_testnet_service_summary,
    serve_live_strategy,
    serve_testnet_strategy,
)
from qporter_lite.execution.testnet import BinanceTestnetExecutor
from qporter_lite.optimize.runner import (
    merge_optimization_parameter_spaces,
    render_optimization_leaderboard,
    render_optimization_best_summary,
    render_optimization_diagnosis,
    run_timeframe_grid_search,
    run_timeframe_random_search,
)
from qporter_lite.optimize.optuna_runner import run_timeframe_optuna_search
from qporter_lite.optimize.report import write_optimization_report
from qporter_lite.services.doctor import run_doctor
from qporter_lite.services.notifier import TelegramNotifier
from qporter_lite.services.onboard import build_onboard_summary
from qporter_lite.services.progress import ProgressReporter
from qporter_lite.services.runtime_status import (
    summarize_live_service,
    summarize_testnet_service,
)
from qporter_lite.services.telegram_gateway import (
    load_gateway_state,
    render_telegram_gateway_summary,
    serve_telegram_gateway,
    summarize_gateway_runtime,
)
from qporter_lite.strategy import build_strategy
from qporter_lite.strategy_registry.commands import (
    archive_strategy,
    list_strategies,
    scaffold_strategy,
)
from qporter_lite.strategy_registry.scanner import scan_strategy_configs


ROOT_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT_DIR / "config"
STATE_DIR = ROOT_DIR / "state"
DATA_DIR = ROOT_DIR / "data"
BACKTEST_ARTIFACT_DIR = ROOT_DIR / "artifacts" / "backtests"
OPTIMIZE_ARTIFACT_DIR = ROOT_DIR / "artifacts" / "optimizations"
REPORT_ARTIFACT_DIRS = {
    "backtest": BACKTEST_ARTIFACT_DIR,
    "optimize": OPTIMIZE_ARTIFACT_DIR,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="qporter")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("status")
    subparsers.add_parser("healthcheck")
    subparsers.add_parser("onboard")
    subparsers.add_parser("doctor")

    data_parser = subparsers.add_parser("data")
    data_sub = data_parser.add_subparsers(dest="data_command", required=True)
    data_sync = data_sub.add_parser("sync")
    data_sync.add_argument("--symbol", required=True)
    data_sync.add_argument("--timeframe", required=True)
    data_sync.add_argument("--limit", type=int)
    data_sync.add_argument("--years", type=int, default=3)
    data_validate = data_sub.add_parser("validate")
    data_validate.add_argument("--symbol", required=True)
    data_validate.add_argument("--timeframe", required=True)
    data_sub.add_parser("catalog")

    backtest_parser = subparsers.add_parser("backtest")
    backtest_sub = backtest_parser.add_subparsers(
        dest="backtest_command", required=True
    )
    backtest_run = backtest_sub.add_parser("run")
    backtest_run.add_argument("strategy_id")
    backtest_run.add_argument("--symbol", default="BTCUSDT")
    backtest_run.add_argument("--timeframe", default="15m")
    backtest_run.add_argument("--lookback-days", type=int, default=365)
    backtest_run.add_argument("--warmup-bars", type=int)

    optimize_parser = subparsers.add_parser("optimize")
    optimize_sub = optimize_parser.add_subparsers(
        dest="optimize_command", required=True
    )
    optimize_run = optimize_sub.add_parser("run")
    optimize_run.add_argument("strategy_id")
    optimize_run.add_argument("--method", choices=["grid", "random", "optuna"])
    optimize_run.add_argument("--symbol", default="BTCUSDT")
    optimize_run.add_argument("--timeframes")
    optimize_run.add_argument("--lookback-days", type=int)
    optimize_run.add_argument("--max-trials", type=int)
    optimize_run.add_argument("--seed", type=int, default=7)

    exec_parser = subparsers.add_parser("exec")
    exec_sub = exec_parser.add_subparsers(dest="exec_command", required=True)
    stop_parser = exec_sub.add_parser("stop")
    stop_parser.add_argument("--reason", required=True)
    status_parser = exec_sub.add_parser("status")
    status_parser.add_argument("--symbol", default="BTCUSDT")
    healthcheck_parser = exec_sub.add_parser("healthcheck")
    healthcheck_parser.add_argument("--symbol", default="BTCUSDT")
    reconcile_parser = exec_sub.add_parser("reconcile")
    reconcile_parser.add_argument("--symbol", default="BTCUSDT")
    cancel_parser = exec_sub.add_parser("cancel")
    cancel_parser.add_argument("--symbol", default="BTCUSDT")
    flatten_parser = exec_sub.add_parser("flatten")
    flatten_parser.add_argument("--symbol", default="BTCUSDT")
    flatten_parser.add_argument("--no-dry-run", action="store_true")
    testnet_parser = exec_sub.add_parser("testnet")
    testnet_parser.add_argument("strategy_id")
    testnet_parser.add_argument("--symbol", default="BTCUSDT")
    testnet_parser.add_argument("--timeframe")
    testnet_parser.add_argument("--lookback-bars", type=int, default=300)
    testnet_parser.add_argument("--no-dry-run", action="store_true")
    testnet_loop_parser = exec_sub.add_parser("testnet-loop")
    testnet_loop_parser.add_argument("strategy_id")
    testnet_loop_parser.add_argument("--symbol", default="BTCUSDT")
    testnet_loop_parser.add_argument("--timeframe")
    testnet_loop_parser.add_argument("--lookback-bars", type=int, default=300)
    testnet_loop_parser.add_argument("--interval-seconds", type=int, default=60)
    testnet_loop_parser.add_argument("--max-runs", type=int, required=True)
    testnet_loop_parser.add_argument("--no-dry-run", action="store_true")
    testnet_loop_parser.add_argument("--notify", action="store_true")
    serve_testnet_parser = exec_sub.add_parser("serve-testnet")
    serve_testnet_parser.add_argument("strategy_id")
    serve_testnet_parser.add_argument("--symbol", default="BTCUSDT")
    serve_testnet_parser.add_argument("--timeframe", required=True)
    serve_testnet_parser.add_argument("--lookback-bars", type=int, default=300)
    serve_testnet_parser.add_argument("--poll-seconds", type=int, default=30)
    serve_testnet_parser.add_argument("--notify", action="store_true")
    serve_testnet_parser.add_argument("--max-cycles", type=int)
    serve_testnet_parser.add_argument("--no-dry-run", action="store_true")
    live_parser = exec_sub.add_parser("live")
    live_parser.add_argument("strategy_id")
    live_parser.add_argument("--symbol", default="BTCUSDT")
    live_parser.add_argument("--timeframe")
    live_parser.add_argument("--lookback-bars", type=int, default=300)
    live_parser.add_argument("--confirm-live", action="store_true")
    live_parser.add_argument("--max-daily-loss-pct", type=float, default=0.05)
    live_loop_parser = exec_sub.add_parser("live-loop")
    live_loop_parser.add_argument("strategy_id")
    live_loop_parser.add_argument("--symbol", default="BTCUSDT")
    live_loop_parser.add_argument("--timeframe")
    live_loop_parser.add_argument("--lookback-bars", type=int, default=300)
    live_loop_parser.add_argument("--interval-seconds", type=int, default=60)
    live_loop_parser.add_argument("--max-runs", type=int, default=3)
    live_loop_parser.add_argument("--notify", action="store_true")
    live_loop_parser.add_argument("--confirm-live", action="store_true")
    live_loop_parser.add_argument("--max-daily-loss-pct", type=float, default=0.05)
    serve_live_parser = exec_sub.add_parser("serve-live")
    serve_live_parser.add_argument("strategy_id")
    serve_live_parser.add_argument("--symbol", default="BTCUSDT")
    serve_live_parser.add_argument("--timeframe", required=True)
    serve_live_parser.add_argument("--lookback-bars", type=int, default=300)
    serve_live_parser.add_argument("--poll-seconds", type=int, default=30)
    serve_live_parser.add_argument("--notify", action="store_true")
    serve_live_parser.add_argument("--max-cycles", type=int)
    serve_live_parser.add_argument("--confirm-live", action="store_true")
    serve_live_parser.add_argument("--max-daily-loss-pct", type=float, default=0.05)
    order_parser = exec_sub.add_parser("order")
    order_parser.add_argument("--symbol", default="BTCUSDT")
    order_parser.add_argument("--side", choices=["long", "short"], required=True)
    order_parser.add_argument(
        "--type", choices=["market", "limit", "stop"], default="market"
    )
    order_parser.add_argument("--quantity", type=float, required=True)
    order_parser.add_argument("--limit-price", type=float)
    order_parser.add_argument("--stop-price", type=float)
    order_parser.add_argument("--no-dry-run", action="store_true")

    strategy_parser = subparsers.add_parser("strategy")
    strategy_sub = strategy_parser.add_subparsers(
        dest="strategy_command", required=True
    )
    strategy_sub.add_parser("list")
    show_parser = strategy_sub.add_parser("show")
    show_parser.add_argument("strategy_id")
    scaffold_parser = strategy_sub.add_parser("scaffold")
    scaffold_parser.add_argument("strategy_id")
    archive_parser = strategy_sub.add_parser("archive")
    archive_parser.add_argument("strategy_id")

    report_parser = subparsers.add_parser("report")
    report_sub = report_parser.add_subparsers(dest="report_command", required=True)
    report_latest = report_sub.add_parser("latest")
    report_latest.add_argument(
        "--kind", choices=["all", "backtest", "optimize"], default="all"
    )
    report_show = report_sub.add_parser("show")
    report_show.add_argument("target")
    report_show.add_argument("--kind", choices=["backtest", "optimize"])

    telegram_parser = subparsers.add_parser("telegram")
    telegram_sub = telegram_parser.add_subparsers(
        dest="telegram_command", required=True
    )
    telegram_serve = telegram_sub.add_parser("serve")
    telegram_serve.add_argument("--poll-seconds", type=int, default=5)
    telegram_serve.add_argument("--fetch-timeout", type=int, default=20)
    telegram_serve.add_argument("--max-cycles", type=int)

    return parser


def cmd_status() -> int:
    state = load_execution_state(STATE_DIR)
    service_summary = summarize_testnet_service(state.details)
    live_service_summary = summarize_live_service(state.details)
    gateway_summary = summarize_gateway_runtime(load_gateway_state(STATE_DIR))
    print("QPorter Lite skeleton ready")
    print("Supported path: backtest -> testnet -> live")
    print(f"emergency_stop: {'on' if state.emergency_stop else 'off'}")
    print(f"last_reconciled_at: {state.last_reconciled_at or 'never'}")
    print(f"last_healthcheck_at: {state.last_healthcheck_at or 'never'}")
    print(f"testnet_service_health: {service_summary['health']}")
    print(f"testnet_service_run_id: {service_summary['run_id']}")
    print(f"testnet_service_last_seen_at: {service_summary['last_seen_at']}")
    print(f"testnet_service_last_error: {service_summary['last_error']}")
    print(f"live_service_health: {live_service_summary['health']}")
    print(f"live_service_run_id: {live_service_summary['run_id']}")
    print(f"live_service_last_seen_at: {live_service_summary['last_seen_at']}")
    print(f"live_service_last_error: {live_service_summary['last_error']}")
    print(f"telegram_gateway_health: {gateway_summary['health']}")
    print(f"telegram_gateway_run_id: {gateway_summary['run_id']}")
    print(f"telegram_gateway_last_fetch_at: {gateway_summary['last_fetch_at']}")
    return 0


def cmd_healthcheck() -> int:
    state = mark_healthcheck(STATE_DIR, details={"health": "ok"})
    print("health: ok")
    print(f"last_healthcheck_at: {state.last_healthcheck_at}")
    return 0


def cmd_onboard() -> int:
    for line in build_onboard_summary(ROOT_DIR):
        print(line)
    return 0


def cmd_doctor() -> int:
    for line in run_doctor(ROOT_DIR):
        print(line)
    return 0


def cmd_data_sync(symbol: str, timeframe: str, limit: int | None, years: int) -> int:
    if limit is not None:
        frame = fetch_binance_futures_klines(
            symbol=symbol, interval=timeframe, limit=limit
        )
    else:
        end_ts = pd.Timestamp.now(tz="UTC")
        start_ts = end_ts - pd.Timedelta(days=365 * years)
        progress = ProgressReporter(
            total=max(int((end_ts - start_ts).total_seconds()), 1),
            desc="数据同步",
            unit="s",
        )
        try:
            frame = fetch_binance_futures_klines_range(
                symbol=symbol,
                interval=timeframe,
                start_time_ms=int(start_ts.timestamp() * 1000),
                end_time_ms=int(end_ts.timestamp() * 1000),
                progress_callback=lambda current, total: progress.update(
                    int(current / 1000), int(total / 1000)
                ),
            )
        finally:
            progress.close()
    if frame.empty:
        raise SystemExit("No data returned from Binance Futures API")
    path = write_market_data_csv(
        DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe, frame=frame
    )
    print(f"synced_rows: {len(frame)}")
    print(f"data_file: {path.relative_to(ROOT_DIR)}")
    print(f"start_ts: {frame.index.min()}")
    print(f"end_ts: {frame.index.max()}")
    return 0


def cmd_data_validate(symbol: str, timeframe: str) -> int:
    frame = load_market_data_csv(
        DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe
    )
    report = analyze_ohlcv(frame, timeframe)
    if report.errors:
        print("validation: failed")
        for error in report.errors:
            print(f"error: {error}")
        return 1
    print("validation: ok")
    print(f"rows: {report.row_count}")
    print(f"start_ts: {report.start_ts}")
    print(f"end_ts: {report.end_ts}")
    print(f"gap_count: {report.gap_count}")
    if report.warnings:
        for warning in report.warnings:
            print(f"warning: {warning}")
    return 0


def cmd_data_catalog() -> int:
    entries = load_catalog(DATA_DIR)
    summary = summarize_catalog(entries)
    print(f"catalog_entries: {summary.entry_count}")
    print(f"catalog_symbols: {summary.symbols}")
    print(f"catalog_timeframes: {summary.timeframes}")
    print(f"catalog_latest_end_ts: {summary.latest_end_ts or 'none'}")
    for entry in entries:
        print(f"{entry.symbol}\t{entry.timeframe}\t{entry.rows}\t{entry.path}")
    return 0


def cmd_backtest_run(
    strategy_id: str,
    symbol: str,
    timeframe: str,
    lookback_days: int,
    warmup_bars: int | None,
) -> int:
    frame = load_market_data_csv(
        DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe
    )
    errors = validate_ohlcv(frame)
    if errors:
        raise SystemExit(f"Data validation failed: {', '.join(errors)}")
    config = resolve_strategy_config(CONFIG_DIR, strategy_id, RuntimeMode.BACKTEST)
    config.symbol = symbol
    config.timeframe = timeframe
    strategy = build_strategy(strategy_id, config)
    effective_warmup_bars = strategy.warmup_bars if warmup_bars is None else warmup_bars
    evaluation_end = frame.index.max()
    evaluation_start = max(
        frame.index.min(), evaluation_end - pd.Timedelta(days=lookback_days)
    )
    trading_start_index = int(frame.index.searchsorted(evaluation_start))
    slice_start_index = max(0, trading_start_index - effective_warmup_bars)
    sliced_frame = frame.iloc[slice_start_index:].copy()
    sliced_frame.attrs["symbol"] = symbol
    adjusted_trading_start = max(0, trading_start_index - slice_start_index)
    engine = BacktestEngine(broker=BrokerSimulator())
    progress = ProgressReporter(total=len(sliced_frame), desc="回测进度", unit="bar")
    result = engine.run(
        strategy,
        sliced_frame,
        config,
        warmup_bars=0,
        trading_start_index=adjusted_trading_start,
        progress_callback=progress.update,
    )
    progress.close()
    summary = calculate_summary(result, initial_cash=engine.broker.initial_cash)
    relative_report_path = str(
        (BACKTEST_ARTIFACT_DIR / f"{result.run_id}.json").relative_to(ROOT_DIR)
    )
    narrative = render_backtest_summary_text(
        summary=summary,
        bars_processed=result.bars_processed,
        evaluation_start=str(evaluation_start),
        evaluation_end=str(evaluation_end),
        warmup_bars=effective_warmup_bars,
        report_path=relative_report_path,
    )
    report_path = write_report(
        BACKTEST_ARTIFACT_DIR, result, summary, config=config, narrative=narrative
    )
    print(narrative)
    return 0


def cmd_optimize_run(
    strategy_id: str,
    method: str,
    symbol: str,
    timeframes: str,
    lookback_days: int,
    max_trials: int,
    seed: int,
) -> int:
    optimize_spec = _load_optimize_spec(strategy_id)
    optimize_spec_model = load_optimize_config(CONFIG_DIR, strategy_id)
    timeframe_list = (
        [item.strip() for item in timeframes.split(",") if item.strip()]
        if timeframes
        else list(optimize_spec["timeframes"])
    )
    effective_lookback_days = (
        lookback_days
        if lookback_days is not None
        else int(optimize_spec["lookback_days"])
    )
    effective_method = method or str(optimize_spec["default_method"])
    effective_max_trials = (
        max_trials
        if max_trials is not None
        else int(optimize_spec["random_max_trials"])
    )

    data_by_timeframe: dict[str, pd.DataFrame] = {}
    for timeframe in timeframe_list:
        frame = _load_or_build_timeframe_frame(symbol=symbol, timeframe=timeframe)
        errors = validate_ohlcv(frame)
        if errors:
            raise SystemExit(f"{timeframe} 数据校验失败: {', '.join(errors)}")
        data_by_timeframe[timeframe] = frame

    config = resolve_strategy_config(CONFIG_DIR, strategy_id, RuntimeMode.BACKTEST)
    config.symbol = symbol

    parameter_space = merge_optimization_parameter_spaces(
        timeframes=timeframe_list,
        strategy_parameter_space=optimize_spec["parameter_space"],
        trade_management_parameter_space=optimize_spec[
            "trade_management_parameter_space"
        ],
    )
    print("标准调参流程")
    print(f"策略：{strategy_id}")
    print(f"方法：{effective_method}")
    print(f"周期：{', '.join(timeframe_list)}")
    print(f"回看天数：{effective_lookback_days}")
    print(f"策略参数空间：{optimize_spec['parameter_space']}")
    print(f"交易管理参数空间：{optimize_spec['trade_management_parameter_space']}")
    progress = ProgressReporter(
        total=_estimate_optimize_trials(
            effective_method, parameter_space, effective_max_trials
        ),
        desc="调参进度",
        unit="trial",
    )
    try:
        if effective_method == "grid":
            result = run_timeframe_grid_search(
                strategy_id=strategy_id,
                data_by_timeframe=data_by_timeframe,
                base_config=config,
                parameter_grid=parameter_space,
                lookback_days=effective_lookback_days,
                progress_callback=progress.update,
            )
        elif effective_method == "random":
            result = run_timeframe_random_search(
                strategy_id=strategy_id,
                data_by_timeframe=data_by_timeframe,
                base_config=config,
                parameter_space=parameter_space,
                max_trials=effective_max_trials,
                lookback_days=effective_lookback_days,
                seed=seed,
                progress_callback=progress.update,
            )
            print(f"随机试验数：{effective_max_trials}")
        else:
            try:
                result = run_timeframe_optuna_search(
                    strategy_id=strategy_id,
                    data_by_timeframe=data_by_timeframe,
                    base_config=config,
                    parameter_space=parameter_space,
                    n_trials=effective_max_trials,
                    lookback_days=effective_lookback_days,
                    progress_callback=progress.update,
                )
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
            print(f"Optuna 试验数：{effective_max_trials}")
    finally:
        progress.close()
    print("---")
    print(render_optimization_leaderboard(result, limit=min(10, len(result.trials))))
    if result.best is not None:
        print("---")
        print(render_optimization_best_summary(result))
        print(render_optimization_diagnosis(result))
    _, report_path = write_optimization_report(
        OPTIMIZE_ARTIFACT_DIR,
        strategy_id=strategy_id,
        method=effective_method,
        symbol=symbol,
        lookback_days=effective_lookback_days,
        optimize_spec=optimize_spec_model,
        base_config=config,
        result=result,
        leaderboard_limit=min(10, len(result.trials)),
    )
    print(f"调参报告文件：{report_path.relative_to(ROOT_DIR)}")
    return 0


def cmd_exec_stop(reason: str) -> int:
    state = emergency_stop(STATE_DIR, reason)
    print("emergency_stop: on")
    print(f"reason: {state.last_stop_reason}")
    return 0


def cmd_exec_status(symbol: str) -> int:
    state = load_execution_state(STATE_DIR)
    executor = BinanceTestnetExecutor(read_only=True)
    snapshot = executor.get_status_snapshot(symbol)
    print("execution status")
    print(f"mode: {snapshot.context.mode.value}")
    print(f"exchange_id: {snapshot.context.exchange_id}")
    print(f"symbol: {snapshot.context.symbol}")
    print(f"read_only: {'on' if snapshot.context.read_only else 'off'}")
    print(f"credentials_ok: {'yes' if snapshot.credentials_ok else 'no'}")
    print(f"snapshot_source: {snapshot.snapshot_source}")
    print(f"reconcile_status: {state.details.get('reconcile_status', 'unknown')}")
    print(
        f"reconcile_divergence_count: {len(state.details.get('reconcile_divergences', []))}"
    )
    if snapshot.missing_credentials:
        print(f"missing_credentials: {', '.join(snapshot.missing_credentials)}")
    if snapshot.account is None:
        print("account: unavailable")
    else:
        print(f"account.balance: {snapshot.account.balance}")
        print(f"account.equity: {snapshot.account.equity}")
        print(f"account.available_balance: {snapshot.account.available_balance}")
    print(f"open_positions: {len(snapshot.positions)}")
    for position in snapshot.positions:
        print(
            f"position: {position.symbol} {position.side.value} qty={position.quantity} "
            f"entry={position.entry_price}"
        )
    print(f"open_orders: {len(snapshot.open_orders)}")
    for order in snapshot.open_orders:
        print(
            f"order: {order.symbol} {order.side.value} {order.order_type.value} "
            f"qty={order.quantity} status={order.status}"
        )
    if snapshot.warnings:
        print(f"warnings: {', '.join(snapshot.warnings)}")
    if snapshot.errors:
        print(f"errors: {', '.join(snapshot.errors)}")
    return 0


def cmd_exec_healthcheck(symbol: str) -> int:
    current_state = load_execution_state(STATE_DIR)
    executor = BinanceTestnetExecutor(read_only=True)
    health = executor.run_healthcheck(symbol)
    divergence_active = has_active_reconcile_divergence(current_state)
    checks = list(health.checks)
    checks.append(
        f"reconcile_status: {current_state.details.get('reconcile_status', 'unknown')}"
    )
    checks.append(
        f"reconcile_divergences: {len(current_state.details.get('reconcile_divergences', []))}"
    )
    if divergence_active:
        checks.append("reconcile_state: degraded")
    effective_ok = health.ok and not divergence_active
    state = mark_healthcheck(
        STATE_DIR,
        details={
            "exec_healthcheck": "ok" if effective_ok else "degraded",
            "exec_symbol": symbol,
            "exec_checks": checks,
            "exec_snapshot_source": health.snapshot.snapshot_source,
            "exec_errors": list(health.snapshot.errors),
        },
    )
    print(f"health: {'ok' if effective_ok else 'degraded'}")
    for check in checks:
        print(check)
    print(f"last_healthcheck_at: {state.last_healthcheck_at}")
    return 0


def cmd_exec_reconcile(symbol: str = "BTCUSDT") -> int:
    previous_state = load_execution_state(STATE_DIR)
    executor = BinanceTestnetExecutor(read_only=True)
    snapshot = executor.get_status_snapshot(symbol)
    report = build_testnet_reconcile_report(previous_state, snapshot)
    state = reconcile_testnet_snapshot(
        STATE_DIR,
        snapshot,
        details={
            "reconcile": "ok",
            "reconcile_divergences": list(report.divergences),
            "local_open_order_count": report.local_open_order_count,
            "local_open_position_count": report.local_open_position_count,
            "local_account_balance": report.local_account_balance,
        },
    )
    print("reconcile: ok")
    print(f"last_reconciled_at: {state.last_reconciled_at}")
    print(f"snapshot_source: {snapshot.snapshot_source}")
    print(f"reconcile_status: {report.status}")
    print(
        f"local_open_order_count: {report.local_open_order_count if report.local_open_order_count is not None else 'none'}"
    )
    print(f"open_order_count: {len(snapshot.open_orders)}")
    print(
        "local_open_position_count: "
        f"{report.local_open_position_count if report.local_open_position_count is not None else 'none'}"
    )
    print(f"open_position_count: {len(snapshot.positions)}")
    print(
        "local_account_balance: "
        f"{report.local_account_balance if report.local_account_balance is not None else 'none'}"
    )
    print(
        "remote_account_balance: "
        f"{report.remote_account_balance if report.remote_account_balance is not None else 'none'}"
    )
    if report.divergences:
        for divergence in report.divergences:
            print(f"divergence: {divergence}")
    else:
        print("divergence: none")
    return 0


def cmd_exec_cancel(symbol: str = "BTCUSDT") -> int:
    executor = BinanceTestnetExecutor(read_only=False)
    result = executor.cancel_open_orders(symbol)
    print("cancel: ok")
    print(f"symbol: {symbol}")
    print(f"cancelled_order_count: {len(result.cancelled_orders)}")
    for order in result.cancelled_orders:
        order_id = order.exchange_order_id or order.client_order_id or "unknown"
        print(
            f"cancelled_order: {order.symbol} {order.side.value} {order.order_type.value} "
            f"qty={order.quantity} id={order_id} status={order.status}"
        )
    return 0


def cmd_exec_flatten(symbol: str = "BTCUSDT", dry_run: bool = True) -> int:
    executor = BinanceTestnetExecutor(read_only=dry_run)
    result = executor.flatten_symbol(symbol)
    print("flatten: ok")
    print(f"symbol: {symbol}")
    print(f"dry_run: {'on' if dry_run else 'off'}")
    print(f"cancelled_order_count: {len(result.cancelled_orders)}")
    print(f"submitted_order_count: {len(result.submitted_orders)}")
    for order in result.submitted_orders:
        order_id = order.exchange_order_id or order.client_order_id or "unknown"
        print(
            f"flatten_order: {order.symbol} {order.side.value} {order.order_type.value} "
            f"qty={order.quantity} id={order_id} status={order.status}"
        )
    return 0


def cmd_exec_order(
    *,
    symbol: str = "BTCUSDT",
    side: str,
    order_type: str,
    quantity: float,
    limit_price: float | None = None,
    stop_price: float | None = None,
    dry_run: bool = True,
) -> int:
    side_value = SignalSide.LONG if side == "long" else SignalSide.SHORT
    order_type_value = {
        "market": OrderType.MARKET,
        "limit": OrderType.LIMIT,
        "stop": OrderType.STOP,
    }[order_type]
    state = load_execution_state(STATE_DIR)
    if not dry_run:
        safety = evaluate_manual_order_safety(
            ManualOrderSafetyRequest(
                read_only=False,
                emergency_stop=state.emergency_stop,
                remote_enabled=bool(_is_testnet_remote_enabled()),
                last_reconciled_at=state.last_reconciled_at,
                reconcile_divergence_count=len(
                    state.details.get("reconcile_divergences", [])
                ),
            )
        )
        if not safety.allowed:
            print("order: blocked")
            print(f"symbol: {symbol}")
            print(f"side: {side}")
            print(f"type: {order_type}")
            print(f"quantity: {quantity}")
            print("dry_run: off")
            for reason in safety.reasons:
                print(f"safety_reason: {reason}")
            return 1
    executor = BinanceTestnetExecutor(read_only=dry_run)
    result = executor.submit_order_intent(
        OrderIntent(
            strategy_id="operator_manual",
            symbol=symbol,
            side=side_value,
            order_type=order_type_value,
            quantity=quantity,
            limit_price=limit_price,
            stop_price=stop_price,
            metadata={"reason": "manual_operator_order"},
        )
    )
    print("order: ok" if result.accepted else "order: blocked")
    print(f"symbol: {symbol}")
    print(f"side: {side}")
    print(f"type: {order_type}")
    print(f"quantity: {quantity}")
    print(f"dry_run: {'on' if dry_run else 'off'}")
    if limit_price is not None:
        print(f"limit_price: {limit_price}")
    if stop_price is not None:
        print(f"stop_price: {stop_price}")
    if result.order is not None:
        order_id = (
            result.order.exchange_order_id or result.order.client_order_id or "unknown"
        )
        print(
            f"submitted_order: {result.order.symbol} {result.order.side.value} {result.order.order_type.value} "
            f"qty={result.order.quantity} id={order_id} status={result.order.status}"
        )
    print(f"message: {result.message}")
    return 0 if result.accepted else 1


def cmd_exec_testnet(
    strategy_id: str,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str | None = None,
    lookback_bars: int = 300,
    dry_run: bool = True,
) -> int:
    result = run_testnet_strategy_once(
        root_dir=ROOT_DIR,
        config_dir=CONFIG_DIR,
        data_dir=DATA_DIR,
        state_dir=STATE_DIR,
        strategy_id=strategy_id,
        symbol=symbol,
        timeframe=timeframe,
        lookback_bars=lookback_bars,
        dry_run=dry_run,
    )
    print(render_testnet_run_summary(result))
    return 0 if not result.safety_reasons else 1


def cmd_exec_testnet_loop(
    strategy_id: str,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str | None = None,
    lookback_bars: int = 300,
    interval_seconds: int = 60,
    max_runs: int = 1,
    dry_run: bool = True,
    notify: bool = False,
) -> int:
    exit_code = 0
    results = []
    for run_index in range(max_runs):
        result = run_testnet_strategy_once(
            root_dir=ROOT_DIR,
            config_dir=CONFIG_DIR,
            data_dir=DATA_DIR,
            state_dir=STATE_DIR,
            strategy_id=strategy_id,
            symbol=symbol,
            timeframe=timeframe,
            lookback_bars=lookback_bars,
            dry_run=dry_run,
        )
        results.append(result)
        print(f"loop_run: {run_index + 1}/{max_runs}")
        print(render_testnet_run_summary(result))
        if result.safety_reasons:
            exit_code = 1
        if run_index + 1 < max_runs and interval_seconds > 0:
            time.sleep(interval_seconds)
    loop_result = TestnetAutoLoopResult(
        run_id=generate_run_id("testnet_loop"),
        strategy_id=strategy_id,
        symbol=symbol,
        timeframe=timeframe or "default",
        dry_run=dry_run,
        loop_count=len(results),
        accepted_order_count=sum(item.accepted_order_count for item in results),
        blocked_order_count=sum(item.blocked_order_count for item in results),
        duplicate_signal_block_count=sum(
            1 for item in results if item.duplicate_signal_blocked
        ),
        blocked_run_count=sum(1 for item in results if item.safety_reasons),
        child_run_ids=[item.run_id for item in results],
    )
    loop_result.report_path = write_testnet_loop_report(
        ROOT_DIR / "artifacts" / "runs", loop_result
    )
    print(render_testnet_loop_summary(loop_result))
    if notify and (
        loop_result.blocked_run_count > 0 or loop_result.blocked_order_count > 0
    ):
        notifier = TelegramNotifier()
        notification = notifier.send(
            render_testnet_loop_summary(loop_result),
            dry_run=False,
        )
        print(f"notification: {notification.message}")
    return exit_code


def cmd_exec_serve_testnet(
    strategy_id: str,
    *,
    symbol: str,
    timeframe: str,
    lookback_bars: int,
    poll_seconds: int,
    notify: bool,
    max_cycles: int | None,
    dry_run: bool,
) -> int:
    result = serve_testnet_strategy(
        root_dir=ROOT_DIR,
        config_dir=CONFIG_DIR,
        data_dir=DATA_DIR,
        state_dir=STATE_DIR,
        strategy_id=strategy_id,
        symbol=symbol,
        timeframe=timeframe,
        lookback_bars=lookback_bars,
        poll_seconds=poll_seconds,
        dry_run=dry_run,
        notify=notify,
        max_cycles=max_cycles,
    )
    print(render_testnet_service_summary(result))
    return 0 if result.blocked_cycle_count == 0 else 1


def cmd_exec_live(
    strategy_id: str,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str | None = None,
    lookback_bars: int = 300,
    confirm_live: bool = False,
    max_daily_loss_pct: float = 0.05,
) -> int:
    executor: BinanceLiveExecutor | None = None
    result = run_live_strategy_once(
        root_dir=ROOT_DIR,
        config_dir=CONFIG_DIR,
        data_dir=DATA_DIR,
        state_dir=STATE_DIR,
        strategy_id=strategy_id,
        symbol=symbol,
        timeframe=timeframe,
        lookback_bars=lookback_bars,
        live_confirmed=confirm_live,
        max_daily_loss_pct=max_daily_loss_pct,
        executor=executor,
    )
    print(render_live_run_summary(result))
    return 0 if not result.safety_reasons else 1


def cmd_exec_live_loop(
    strategy_id: str,
    *,
    symbol: str = "BTCUSDT",
    timeframe: str | None = None,
    lookback_bars: int = 300,
    interval_seconds: int = 60,
    max_runs: int = 3,
    notify: bool = False,
    confirm_live: bool = False,
    max_daily_loss_pct: float = 0.05,
) -> int:
    exit_code = 0
    results: list[LiveAutoRunResult] = []
    notifier = TelegramNotifier() if notify else None
    executor: BinanceLiveExecutor | None = None
    for run_index in range(max_runs):
        result = run_live_strategy_once(
            root_dir=ROOT_DIR,
            config_dir=CONFIG_DIR,
            data_dir=DATA_DIR,
            state_dir=STATE_DIR,
            strategy_id=strategy_id,
            symbol=symbol,
            timeframe=timeframe,
            lookback_bars=lookback_bars,
            live_confirmed=confirm_live,
            max_daily_loss_pct=max_daily_loss_pct,
            executor=executor,
        )
        results.append(result)
        print(f"loop_run: {run_index + 1}/{max_runs}")
        print(render_live_run_summary(result))
        if result.safety_reasons:
            exit_code = 1
            if notifier is not None:
                notification = notifier.send(
                    render_live_run_summary(result), dry_run=False
                )
                print(f"notification: {notification.message}")
        if run_index + 1 < max_runs and interval_seconds > 0:
            time.sleep(interval_seconds)

    print("Live 有界循环完成")
    print(f"loop_count: {len(results)}")
    print(f"accepted_order_count: {sum(item.accepted_order_count for item in results)}")
    print(f"blocked_order_count: {sum(item.blocked_order_count for item in results)}")
    print(f"blocked_run_count: {sum(1 for item in results if item.safety_reasons)}")
    return exit_code


def cmd_exec_serve_live(
    strategy_id: str,
    *,
    symbol: str,
    timeframe: str,
    lookback_bars: int,
    poll_seconds: int,
    notify: bool,
    max_cycles: int | None,
    confirm_live: bool,
    max_daily_loss_pct: float,
) -> int:
    result: LiveServiceResult = serve_live_strategy(
        root_dir=ROOT_DIR,
        config_dir=CONFIG_DIR,
        data_dir=DATA_DIR,
        state_dir=STATE_DIR,
        strategy_id=strategy_id,
        symbol=symbol,
        timeframe=timeframe,
        lookback_bars=lookback_bars,
        poll_seconds=poll_seconds,
        live_confirmed=confirm_live,
        max_daily_loss_pct=max_daily_loss_pct,
        notify=notify,
        max_cycles=max_cycles,
    )
    print(render_live_service_summary(result))
    return 0 if result.blocked_cycle_count == 0 else 1


def cmd_strategy_list() -> int:
    manifests = scan_strategy_configs(CONFIG_DIR)
    for manifest in manifests:
        print(
            f"{manifest.strategy_id}\t{manifest.status.value}\t"
            f"{manifest.source_type}\t{manifest.updated_at}"
        )
    return 0


def cmd_strategy_show(strategy_id: str) -> int:
    manifests = {
        manifest.strategy_id: manifest for manifest in scan_strategy_configs(CONFIG_DIR)
    }
    manifest = manifests.get(strategy_id)
    if manifest is None:
        raise SystemExit(f"Unknown strategy: {strategy_id}")
    config = resolve_strategy_config(CONFIG_DIR, strategy_id, RuntimeMode.BACKTEST)
    optimize_spec = _load_optimize_spec(strategy_id)
    print(f"strategy_id: {manifest.strategy_id}")
    print(f"display_name: {manifest.display_name}")
    print(f"description: {manifest.description}")
    print(f"tags: {manifest.tags}")
    print(f"recommended_timeframes: {manifest.recommended_timeframes}")
    print(f"created_at: {manifest.created_at}")
    print(f"updated_at: {manifest.updated_at}")
    print(f"status: {manifest.status.value}")
    print(f"source_type: {manifest.source_type}")
    print(f"entry_file: {manifest.entry_file}")
    print(f"config_file: {manifest.config_file}")
    print(f"symbol: {config.symbol}")
    print(f"timeframe: {config.timeframe}")
    print(f"parameters: {config.parameters}")
    print(f"trade_management: {config.trade_management}")
    print(f"optimize.default_method: {optimize_spec['default_method']}")
    print(f"optimize.timeframes: {optimize_spec['timeframes']}")
    print(f"optimize.lookback_days: {optimize_spec['lookback_days']}")
    print(f"optimize.random_max_trials: {optimize_spec['random_max_trials']}")
    print(f"optimize.parameter_space: {optimize_spec['parameter_space']}")
    print(
        "optimize.trade_management_parameter_space: "
        f"{optimize_spec['trade_management_parameter_space']}"
    )
    return 0


def cmd_strategy_scaffold(strategy_id: str) -> int:
    config_path, entry_path = scaffold_strategy(ROOT_DIR, strategy_id)
    print(f"scaffolded_strategy: {strategy_id}")
    print(f"config_file: {config_path.relative_to(ROOT_DIR)}")
    print(f"entry_file: {entry_path.relative_to(ROOT_DIR)}")
    print(f"next_step: qporter strategy show {strategy_id}")
    print(
        f"next_step: qporter backtest run {strategy_id} --symbol BTCUSDT --timeframe 1h"
    )
    return 0


def cmd_strategy_archive(strategy_id: str) -> int:
    config_path = archive_strategy(CONFIG_DIR, strategy_id)
    print(f"archived_strategy: {strategy_id}")
    print(f"config_file: {config_path.relative_to(ROOT_DIR)}")
    return 0


def cmd_report_latest(kind: str) -> int:
    kinds = list(REPORT_ARTIFACT_DIRS.keys()) if kind == "all" else [kind]
    seen_any = False
    for report_kind in kinds:
        report_path = _find_latest_report(REPORT_ARTIFACT_DIRS[report_kind])
        if report_path is None:
            print(f"report_kind: {report_kind}")
            print("latest_report: none")
            continue
        seen_any = True
        print(_render_report_view(report_path, report_kind))
    return 0 if seen_any or kind == "all" else 1


def cmd_report_show(target: str, kind: str | None = None) -> int:
    report_path, report_kind = _resolve_report_target(target, kind)
    print(_render_report_view(report_path, report_kind))
    return 0


def cmd_telegram_serve(
    *, poll_seconds: int, fetch_timeout: int, max_cycles: int | None
) -> int:
    result = serve_telegram_gateway(
        root_dir=ROOT_DIR,
        state_dir=STATE_DIR,
        poll_seconds=poll_seconds,
        fetch_timeout=fetch_timeout,
        max_cycles=max_cycles,
    )
    print(render_telegram_gateway_summary(result))
    return 0


def _default_parameter_space(
    strategy_id: str, timeframes: list[str]
) -> dict[str, list]:
    raise SystemExit("legacy helper should not be used")


def _load_or_build_timeframe_frame(*, symbol: str, timeframe: str) -> pd.DataFrame:
    target = DATA_DIR / "raw" / "binance_usdm" / symbol / f"{timeframe}.csv"
    if target.exists():
        return load_market_data_csv(
            DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe
        )
    base_frame = load_market_data_csv(
        DATA_DIR, source="binance_usdm", symbol=symbol, timeframe="15m"
    )
    derived = resample_ohlcv(base_frame, timeframe)
    write_market_data_csv(
        DATA_DIR,
        source="binance_usdm",
        symbol=symbol,
        timeframe=timeframe,
        frame=derived,
    )
    return derived


def _load_optimize_spec(strategy_id: str) -> dict:
    try:
        spec = load_optimize_config(CONFIG_DIR, strategy_id)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    return {
        "default_method": spec.default_method,
        "timeframes": spec.timeframes,
        "lookback_days": spec.lookback_days,
        "random_max_trials": spec.random_max_trials,
        "parameter_space": spec.parameter_space,
        "trade_management_parameter_space": spec.trade_management_parameter_space,
    }


def _estimate_optimize_trials(
    method: str, parameter_space: dict[str, list], max_trials: int
) -> int:
    if method in {"random", "optuna"}:
        return max_trials
    total = 1
    for values in parameter_space.values():
        total *= len(values)
    return total


def _find_latest_report(directory: Path) -> Path | None:
    if not directory.exists():
        return None
    candidates = sorted(
        directory.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True
    )
    return candidates[0] if candidates else None


def _resolve_report_target(target: str, kind: str | None) -> tuple[Path, str]:
    target_path = Path(target)
    if target_path.exists():
        return _normalize_report_path(target_path, kind)

    if target_path.suffix in {".json", ".txt"}:
        search_names = [target_path.name]
    else:
        search_names = [f"{target}.json", f"{target}.summary.txt"]
    kinds = [kind] if kind is not None else list(REPORT_ARTIFACT_DIRS.keys())
    for report_kind in kinds:
        directory = REPORT_ARTIFACT_DIRS[report_kind]
        for name in search_names:
            candidate = directory / name
            if candidate.exists():
                return _normalize_report_path(candidate, report_kind)
    raise SystemExit(f"Unknown report target: {target}")


def _normalize_report_path(path: Path, kind: str | None) -> tuple[Path, str]:
    report_kind = kind or _infer_report_kind(path)
    if path.suffix == ".txt":
        json_name = path.name.replace(".summary.txt", ".json")
        json_path = path.with_name(json_name)
        if json_path.exists():
            return json_path, report_kind
    return path, report_kind


def _infer_report_kind(path: Path) -> str:
    normalized = str(path)
    if "optimizations" in normalized:
        return "optimize"
    return "backtest"


def _render_report_view(report_path: Path, report_kind: str) -> str:
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    summary_path = report_path.with_name(
        report_path.name.replace(".json", ".summary.txt")
    )
    lines = [
        f"report_kind: {report_kind}",
        f"report_file: {_format_report_path(report_path)}",
        f"summary_file: {_format_report_path(summary_path) if summary_path.exists() else 'none'}",
    ]
    run_id = payload.get("run_id") or report_path.stem
    lines.append(f"run_id: {run_id}")
    strategy_id = payload.get("strategy_id")
    if strategy_id is not None:
        lines.append(f"strategy_id: {strategy_id}")
    symbol = payload.get("symbol") or payload.get("config", {}).get("symbol")
    if symbol is not None:
        lines.append(f"symbol: {symbol}")
    timeframe = payload.get("config", {}).get("timeframe")
    if timeframe is not None:
        lines.append(f"timeframe: {timeframe}")
    method = payload.get("method")
    if method is not None:
        lines.append(f"method: {method}")
    summary_text = _read_report_summary_text(report_path, payload)
    if summary_text:
        lines.append("---")
        lines.append(summary_text)
    return "\n".join(lines)


def _read_report_summary_text(report_path: Path, payload: dict) -> str:
    summary_path = report_path.with_name(
        report_path.name.replace(".json", ".summary.txt")
    )
    if summary_path.exists():
        return summary_path.read_text(encoding="utf-8").strip()
    if "narrative" in payload and payload["narrative"]:
        return str(payload["narrative"]).strip()
    if "best_summary_text" in payload:
        parts = [
            payload.get("leaderboard_text", "").strip(),
            payload.get("best_summary_text", "").strip(),
        ]
        diagnosis = str(payload.get("diagnosis_text", "")).strip()
        if diagnosis:
            parts.append(diagnosis)
        return "\n---\n".join(part for part in parts if part)
    return ""


def _format_report_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT_DIR))
    except ValueError:
        return str(path)


def _is_testnet_remote_enabled() -> bool:
    return os.getenv("QPORTER_TESTNET_REMOTE", "").lower() in {"1", "true", "yes"}


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "status":
        return cmd_status()
    if args.command == "healthcheck":
        return cmd_healthcheck()
    if args.command == "onboard":
        return cmd_onboard()
    if args.command == "doctor":
        return cmd_doctor()
    if args.command == "data":
        if args.data_command == "sync":
            return cmd_data_sync(args.symbol, args.timeframe, args.limit, args.years)
        if args.data_command == "validate":
            return cmd_data_validate(args.symbol, args.timeframe)
        if args.data_command == "catalog":
            return cmd_data_catalog()
    if args.command == "backtest":
        if args.backtest_command == "run":
            return cmd_backtest_run(
                args.strategy_id,
                args.symbol,
                args.timeframe,
                args.lookback_days,
                args.warmup_bars,
            )
    if args.command == "optimize":
        if args.optimize_command == "run":
            return cmd_optimize_run(
                args.strategy_id,
                args.method,
                args.symbol,
                args.timeframes,
                args.lookback_days,
                args.max_trials,
                args.seed,
            )
    if args.command == "exec":
        if args.exec_command == "stop":
            return cmd_exec_stop(args.reason)
        if args.exec_command == "status":
            return cmd_exec_status(args.symbol)
        if args.exec_command == "healthcheck":
            return cmd_exec_healthcheck(args.symbol)
        if args.exec_command == "reconcile":
            return cmd_exec_reconcile(args.symbol)
        if args.exec_command == "cancel":
            return cmd_exec_cancel(args.symbol)
        if args.exec_command == "flatten":
            return cmd_exec_flatten(args.symbol, dry_run=not args.no_dry_run)
        if args.exec_command == "testnet":
            return cmd_exec_testnet(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                dry_run=not args.no_dry_run,
            )
        if args.exec_command == "testnet-loop":
            return cmd_exec_testnet_loop(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                interval_seconds=args.interval_seconds,
                max_runs=args.max_runs,
                dry_run=not args.no_dry_run,
                notify=args.notify,
            )
        if args.exec_command == "serve-testnet":
            return cmd_exec_serve_testnet(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                poll_seconds=args.poll_seconds,
                notify=args.notify,
                max_cycles=args.max_cycles,
                dry_run=not args.no_dry_run,
            )
        if args.exec_command == "live":
            return cmd_exec_live(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                confirm_live=args.confirm_live,
                max_daily_loss_pct=args.max_daily_loss_pct,
            )
        if args.exec_command == "live-loop":
            return cmd_exec_live_loop(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                interval_seconds=args.interval_seconds,
                max_runs=args.max_runs,
                notify=args.notify,
                confirm_live=args.confirm_live,
                max_daily_loss_pct=args.max_daily_loss_pct,
            )
        if args.exec_command == "serve-live":
            return cmd_exec_serve_live(
                args.strategy_id,
                symbol=args.symbol,
                timeframe=args.timeframe,
                lookback_bars=args.lookback_bars,
                poll_seconds=args.poll_seconds,
                notify=args.notify,
                max_cycles=args.max_cycles,
                confirm_live=args.confirm_live,
                max_daily_loss_pct=args.max_daily_loss_pct,
            )
        if args.exec_command == "order":
            return cmd_exec_order(
                symbol=args.symbol,
                side=args.side,
                order_type=args.type,
                quantity=args.quantity,
                limit_price=args.limit_price,
                stop_price=args.stop_price,
                dry_run=not args.no_dry_run,
            )
    if args.command == "strategy":
        if args.strategy_command == "list":
            return cmd_strategy_list()
        if args.strategy_command == "show":
            return cmd_strategy_show(args.strategy_id)
        if args.strategy_command == "scaffold":
            return cmd_strategy_scaffold(args.strategy_id)
        if args.strategy_command == "archive":
            return cmd_strategy_archive(args.strategy_id)
    if args.command == "report":
        if args.report_command == "latest":
            return cmd_report_latest(args.kind)
        if args.report_command == "show":
            return cmd_report_show(args.target, args.kind)
    if args.command == "telegram":
        if args.telegram_command == "serve":
            return cmd_telegram_serve(
                poll_seconds=args.poll_seconds,
                fetch_timeout=args.fetch_timeout,
                max_cycles=args.max_cycles,
            )
    raise SystemExit("Unsupported command")


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
from __future__ import annotations

import argparse

from qporter_lite.cli import CONFIG_DIR, DATA_DIR
from qporter_lite.config.resolver import load_optimize_config, resolve_strategy_config
from qporter_lite.core.enums import RuntimeMode
from qporter_lite.data.ingestion import load_market_data_csv, write_market_data_csv
from qporter_lite.data.resample import resample_ohlcv
from qporter_lite.optimize.optuna_runner import run_timeframe_optuna_search
from qporter_lite.optimize.report import write_layered_optimization_report
from qporter_lite.optimize.runner import (
    merge_optimization_parameter_spaces,
    render_layer_comparison,
    render_optimization_best_summary,
    render_optimization_diagnosis,
    render_optimization_leaderboard,
)
from qporter_lite.services.progress import ProgressReporter


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="deep-tune")
    parser.add_argument("strategy_id")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--lookback-days", type=int, default=365)
    parser.add_argument("--layer1-trials", type=int, default=16)
    parser.add_argument("--layer2-trials", type=int, default=20)
    return parser.parse_args()


def _load_strategy_optimize_spec(strategy_id: str) -> dict:
    try:
        spec = load_optimize_config(CONFIG_DIR, strategy_id)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    return {
        "timeframes": list(spec.timeframes),
        "strategy_parameter_space": dict(spec.parameter_space),
        "trade_management_parameter_space": dict(spec.trade_management_parameter_space),
    }


def _load_or_build_frame(symbol: str, timeframe: str):
    if timeframe == "15m":
        return load_market_data_csv(DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe)
    target = DATA_DIR / "raw" / "binance_usdm" / symbol / f"{timeframe}.csv"
    if target.exists():
        return load_market_data_csv(DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe)
    base = load_market_data_csv(DATA_DIR, source="binance_usdm", symbol=symbol, timeframe="15m")
    derived = resample_ohlcv(base, timeframe)
    write_market_data_csv(DATA_DIR, source="binance_usdm", symbol=symbol, timeframe=timeframe, frame=derived)
    return derived


def _build_layer2_space(result) -> dict[str, list]:
    best = result.best
    if best is None:
        raise SystemExit("第一层没有产生可用结果")

    best_timeframes: list[str] = []
    for trial in result.trials:
        if trial.timeframe not in best_timeframes:
            best_timeframes.append(trial.timeframe)
        if len(best_timeframes) == 2:
            break
    if not best_timeframes:
        best_timeframes = [best.timeframe]

    narrowed = {"timeframe": best_timeframes}
    for name, value in best.parameters.items():
        if not isinstance(value, int):
            if isinstance(value, float):
                narrowed[name] = _narrow_float_values(name, value)
            else:
                narrowed[name] = [value]
            continue
        narrowed[name] = _narrow_int_values(name, value)
    return narrowed


def _narrow_float_values(name: str, value: float) -> list[float]:
    if "trade_management." in name:
        span = max(value * 0.25, 0.0025)
        lower = round(max(0.0, value - span), 4)
        upper = round(value + span, 4)
        return sorted({lower, round(value, 4), upper})
    return sorted({round(max(0.0, value * 0.5), 4), round(value, 4), round(value * 1.5, 4)})


def _narrow_int_values(name: str, value: int) -> list[int]:
    step = 20
    if "fast_window" in name:
        step = 5
    elif "slow_window" in name:
        step = 25
    elif "max_holding_bars" in name:
        step = 20
    elif "cooldown_bars" in name:
        step = 1
    elif "confirm_bars" in name:
        step = 1
    return sorted({max(0, value - step), max(1, value), value + step, value + (step * 2)})


def main() -> int:
    args = _parse_args()
    optimize_spec = _load_strategy_optimize_spec(args.strategy_id)
    optimize_spec_model = load_optimize_config(CONFIG_DIR, args.strategy_id)
    layer1_space = merge_optimization_parameter_spaces(
        timeframes=optimize_spec["timeframes"],
        strategy_parameter_space=optimize_spec["strategy_parameter_space"],
        trade_management_parameter_space=optimize_spec["trade_management_parameter_space"],
    )
    config = resolve_strategy_config(CONFIG_DIR, args.strategy_id, RuntimeMode.BACKTEST)
    config.symbol = args.symbol

    print("自适应搜索调参开始")
    print(f"策略：{args.strategy_id}")
    print("模式：两层 Optuna")
    print(f"标的：{args.symbol}")
    print(f"回看区间：最近 {args.lookback_days} 天")
    print("=== 第一层：粗扫 ===")
    print(f"第一层搜索范围：{layer1_space}")

    layer1_frames = {tf: _load_or_build_frame(args.symbol, tf) for tf in layer1_space["timeframe"]}
    layer1_progress = ProgressReporter(total=args.layer1_trials, desc="第一层进度", unit="trial", tty=False)
    layer1_result = run_timeframe_optuna_search(
        strategy_id=args.strategy_id,
        data_by_timeframe=layer1_frames,
        base_config=config,
        parameter_space=layer1_space,
        n_trials=args.layer1_trials,
        lookback_days=args.lookback_days,
        progress_callback=layer1_progress.update,
    )
    layer1_progress.close()
    print("第一层结果排行榜")
    print(render_optimization_leaderboard(layer1_result, limit=min(8, len(layer1_result.trials))))

    layer2_space = _build_layer2_space(layer1_result)
    print("---")
    print("=== 第二层：聚焦细化 ===")
    print(f"第二层搜索范围：{layer2_space}")
    layer2_frames = {tf: _load_or_build_frame(args.symbol, tf) for tf in layer2_space["timeframe"]}
    layer2_progress = ProgressReporter(total=args.layer2_trials, desc="第二层进度", unit="trial", tty=False)
    layer2_result = run_timeframe_optuna_search(
        strategy_id=args.strategy_id,
        data_by_timeframe=layer2_frames,
        base_config=config,
        parameter_space=layer2_space,
        n_trials=args.layer2_trials,
        lookback_days=args.lookback_days,
        progress_callback=layer2_progress.update,
    )
    layer2_progress.close()
    print("第二层结果排行榜")
    print(render_optimization_leaderboard(layer2_result, limit=min(10, len(layer2_result.trials))))

    best1 = layer1_result.best
    best2 = layer2_result.best
    if best1 is None or best2 is None:
        raise SystemExit("自适应搜索调参未产生有效结果")
    print("---")
    print("自适应搜索调参最终结论")
    print(render_optimization_best_summary(layer2_result))
    print(render_optimization_diagnosis(layer2_result))
    print(render_layer_comparison(best1, best2))
    _, report_path = write_layered_optimization_report(
        CONFIG_DIR.parents[0] / "artifacts" / "optimizations",
        strategy_id=args.strategy_id,
        symbol=args.symbol,
        lookback_days=args.lookback_days,
        optimize_spec=optimize_spec_model,
        base_config=config,
        layer1_result=layer1_result,
        layer2_result=layer2_result,
        layer1_trials=args.layer1_trials,
        layer2_trials=args.layer2_trials,
    )
    print(f"调参报告文件：{report_path.relative_to(CONFIG_DIR.parents[0])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

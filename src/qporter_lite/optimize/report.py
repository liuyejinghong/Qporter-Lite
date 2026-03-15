from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from qporter_lite.config.models import OptimizeConfigSpec
from qporter_lite.core.models import StrategyRuntimeConfig, generate_run_id
from qporter_lite.optimize.runner import (
    OptimizationResult,
    OptimizationTrial,
    render_grouped_parameters,
    render_layer_comparison,
    render_optimization_best_summary,
    render_optimization_diagnosis,
    render_optimization_leaderboard,
)


def build_optimization_payload(
    *,
    run_id: str,
    strategy_id: str,
    method: str,
    symbol: str,
    lookback_days: int,
    optimize_spec: OptimizeConfigSpec,
    base_config: StrategyRuntimeConfig,
    result: OptimizationResult,
    leaderboard_limit: int = 10,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "strategy_id": strategy_id,
        "method": method,
        "symbol": symbol,
        "lookback_days": lookback_days,
        "config": {
            "timeframe": base_config.timeframe,
            "parameters": dict(base_config.parameters),
            "trade_management": dict(base_config.trade_management),
        },
        "optimize_spec": {
            "default_method": optimize_spec.default_method,
            "timeframes": list(optimize_spec.timeframes),
            "lookback_days": optimize_spec.lookback_days,
            "random_max_trials": optimize_spec.random_max_trials,
            "parameter_space": dict(optimize_spec.parameter_space),
            "trade_management_parameter_space": dict(optimize_spec.trade_management_parameter_space),
        },
        "leaderboard_text": render_optimization_leaderboard(result, limit=leaderboard_limit),
        "best_summary_text": render_optimization_best_summary(result),
        "diagnosis_text": render_optimization_diagnosis(result),
        "trials": [
            {
                "rank": trial.rank,
                "timeframe": trial.timeframe,
                "parameters": dict(trial.parameters),
                "grouped_parameters": render_grouped_parameters(trial.parameters, inline=False),
                "summary": trial.summary.to_dict(),
            }
            for trial in result.trials
        ],
    }


def write_optimization_report(
    output_dir: Path,
    *,
    strategy_id: str,
    method: str,
    symbol: str,
    lookback_days: int,
    optimize_spec: OptimizeConfigSpec,
    base_config: StrategyRuntimeConfig,
    result: OptimizationResult,
    leaderboard_limit: int = 10,
) -> tuple[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = generate_run_id("optimize")
    report_path = output_dir / f"{run_id}.json"
    payload = build_optimization_payload(
        run_id=run_id,
        strategy_id=strategy_id,
        method=method,
        symbol=symbol,
        lookback_days=lookback_days,
        optimize_spec=optimize_spec,
        base_config=base_config,
        result=result,
        leaderboard_limit=leaderboard_limit,
    )
    report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary_path = output_dir / f"{run_id}.summary.txt"
    summary_lines = [
        "调参结果摘要",
        payload["leaderboard_text"],
        "---",
        payload["best_summary_text"],
        payload["diagnosis_text"],
    ]
    summary_path.write_text("\n".join(summary_lines), encoding="utf-8")
    return run_id, report_path


def write_layered_optimization_report(
    output_dir: Path,
    *,
    strategy_id: str,
    symbol: str,
    lookback_days: int,
    optimize_spec: OptimizeConfigSpec,
    base_config: StrategyRuntimeConfig,
    layer1_result: OptimizationResult,
    layer2_result: OptimizationResult,
    layer1_trials: int,
    layer2_trials: int,
) -> tuple[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = generate_run_id("optimize_layers")
    report_path = output_dir / f"{run_id}.json"
    layer1_best = layer1_result.best
    layer2_best = layer2_result.best
    comparison_text = (
        render_layer_comparison(layer1_best, layer2_best)
        if layer1_best is not None and layer2_best is not None
        else "分层对比：没有足够的有效结果可比较。"
    )
    payload = {
        "run_id": run_id,
        "strategy_id": strategy_id,
        "method": "optuna_two_layer",
        "symbol": symbol,
        "lookback_days": lookback_days,
        "config": {
            "timeframe": base_config.timeframe,
            "parameters": dict(base_config.parameters),
            "trade_management": dict(base_config.trade_management),
        },
        "optimize_spec": {
            "default_method": optimize_spec.default_method,
            "timeframes": list(optimize_spec.timeframes),
            "lookback_days": optimize_spec.lookback_days,
            "random_max_trials": optimize_spec.random_max_trials,
            "parameter_space": dict(optimize_spec.parameter_space),
            "trade_management_parameter_space": dict(optimize_spec.trade_management_parameter_space),
        },
        "layer1": _build_layer_payload(result=layer1_result, trial_budget=layer1_trials, leaderboard_limit=8),
        "layer2": _build_layer_payload(result=layer2_result, trial_budget=layer2_trials, leaderboard_limit=10),
        "comparison_text": comparison_text,
    }
    report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary_path = output_dir / f"{run_id}.summary.txt"
    summary_lines = [
        "两层调参结果摘要",
        payload["layer1"]["leaderboard_text"],
        "---",
        payload["layer2"]["leaderboard_text"],
        "---",
        payload["layer2"]["best_summary_text"],
        payload["layer2"]["diagnosis_text"],
        payload["comparison_text"],
    ]
    summary_path.write_text("\n".join(summary_lines), encoding="utf-8")
    return run_id, report_path


def _build_layer_payload(
    *,
    result: OptimizationResult,
    trial_budget: int,
    leaderboard_limit: int,
) -> dict[str, Any]:
    return {
        "trial_budget": trial_budget,
        "leaderboard_text": render_optimization_leaderboard(result, limit=leaderboard_limit),
        "best_summary_text": render_optimization_best_summary(result),
        "diagnosis_text": render_optimization_diagnosis(result),
        "trials": [
            {
                "rank": trial.rank,
                "timeframe": trial.timeframe,
                "parameters": dict(trial.parameters),
                "grouped_parameters": render_grouped_parameters(trial.parameters, inline=False),
                "summary": trial.summary.to_dict(),
            }
            for trial in result.trials
        ],
    }

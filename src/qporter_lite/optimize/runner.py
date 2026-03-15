from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
import random
from typing import Any, Callable

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.metrics import BacktestSummary, calculate_summary
from qporter_lite.core.models import StrategyRuntimeConfig
from qporter_lite.strategy import build_strategy


@dataclass(slots=True)
class OptimizationTrial:
    rank: int
    timeframe: str
    parameters: dict[str, Any]
    summary: BacktestSummary


@dataclass(slots=True)
class OptimizationResult:
    strategy_id: str
    trials: list[OptimizationTrial] = field(default_factory=list)

    @property
    def best(self) -> OptimizationTrial | None:
        return self.trials[0] if self.trials else None


def split_optimization_parameters(raw_parameters: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    strategy_parameters: dict[str, Any] = {}
    trade_management_parameters: dict[str, Any] = {}
    for key, value in raw_parameters.items():
        if key.startswith("trade_management."):
            trade_management_parameters[key.removeprefix("trade_management.")] = value
        elif key.startswith("strategy."):
            strategy_parameters[key.removeprefix("strategy.")] = value
        else:
            strategy_parameters[key] = value
    return strategy_parameters, trade_management_parameters


def merge_optimization_parameter_spaces(
    *,
    timeframes: list[str],
    strategy_parameter_space: dict[str, list[Any]],
    trade_management_parameter_space: dict[str, list[Any]],
) -> dict[str, list[Any]]:
    merged: dict[str, list[Any]] = {"timeframe": list(timeframes)}
    merged.update({f"strategy.{key}": values for key, values in strategy_parameter_space.items()})
    merged.update(
        {f"trade_management.{key}": values for key, values in trade_management_parameter_space.items()}
    )
    return merged


def run_timeframe_grid_search(
    *,
    strategy_id: str,
    data_by_timeframe: dict[str, pd.DataFrame],
    base_config: StrategyRuntimeConfig,
    parameter_grid: dict[str, list[Any]],
    lookback_days: int = 365,
    initial_cash: float = 10_000.0,
    progress_callback: Callable[[int, int], None] | None = None,
) -> OptimizationResult:
    trials: list[OptimizationTrial] = []
    combinations = _expand_grid(parameter_grid)
    for index, combination in enumerate(combinations, start=1):
        timeframe = str(combination.get("timeframe", base_config.timeframe))
        frame = data_by_timeframe[timeframe]
        raw_parameters = {k: v for k, v in combination.items() if k != "timeframe"}
        strategy_parameters, trade_management_parameters = split_optimization_parameters(raw_parameters)
        config = StrategyRuntimeConfig(
            strategy_id=base_config.strategy_id,
            symbol=base_config.symbol,
            timeframe=timeframe,
            mode=base_config.mode,
            parameters={**base_config.parameters, **strategy_parameters},
            risk=dict(base_config.risk),
            trade_management={**base_config.trade_management, **trade_management_parameters},
        )
        strategy = build_strategy(strategy_id, config)
        run_result = _run_backtest_with_window(
            strategy_id=strategy_id,
            strategy=strategy,
            config=config,
            frame=frame,
            lookback_days=lookback_days,
            initial_cash=initial_cash,
        )
        summary = calculate_summary(run_result, initial_cash=initial_cash)
        trials.append(
            OptimizationTrial(
                rank=0,
                timeframe=timeframe,
                parameters=raw_parameters,
                summary=summary,
            )
        )
        if progress_callback is not None:
            progress_callback(index, len(combinations))
    _rank_trials(trials)
    return OptimizationResult(strategy_id=strategy_id, trials=trials)


def run_timeframe_random_search(
    *,
    strategy_id: str,
    data_by_timeframe: dict[str, pd.DataFrame],
    base_config: StrategyRuntimeConfig,
    parameter_space: dict[str, list[Any]],
    max_trials: int,
    lookback_days: int = 365,
    initial_cash: float = 10_000.0,
    seed: int | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> OptimizationResult:
    rng = random.Random(seed)
    combinations = _sample_parameter_combinations(parameter_space, max_trials=max_trials, rng=rng)
    trials: list[OptimizationTrial] = []
    for index, combination in enumerate(combinations, start=1):
        timeframe = str(combination.get("timeframe", base_config.timeframe))
        frame = data_by_timeframe[timeframe]
        raw_parameters = {k: v for k, v in combination.items() if k != "timeframe"}
        strategy_parameters, trade_management_parameters = split_optimization_parameters(raw_parameters)
        config = StrategyRuntimeConfig(
            strategy_id=base_config.strategy_id,
            symbol=base_config.symbol,
            timeframe=timeframe,
            mode=base_config.mode,
            parameters={**base_config.parameters, **strategy_parameters},
            risk=dict(base_config.risk),
            trade_management={**base_config.trade_management, **trade_management_parameters},
        )
        strategy = build_strategy(strategy_id, config)
        run_result = _run_backtest_with_window(
            strategy_id=strategy_id,
            strategy=strategy,
            config=config,
            frame=frame,
            lookback_days=lookback_days,
            initial_cash=initial_cash,
        )
        summary = calculate_summary(run_result, initial_cash=initial_cash)
        trials.append(
            OptimizationTrial(
                rank=0,
                timeframe=timeframe,
                parameters=raw_parameters,
                summary=summary,
            )
        )
        if progress_callback is not None:
            progress_callback(index, len(combinations))
    _rank_trials(trials)
    return OptimizationResult(strategy_id=strategy_id, trials=trials)


def _run_backtest_with_window(
    *,
    strategy_id: str,
    strategy,
    config: StrategyRuntimeConfig,
    frame: pd.DataFrame,
    lookback_days: int,
    initial_cash: float,
):
    evaluation_end = frame.index.max()
    evaluation_start = max(frame.index.min(), evaluation_end - pd.Timedelta(days=lookback_days))
    trading_start_index = int(frame.index.searchsorted(evaluation_start))
    slice_start_index = max(0, trading_start_index - strategy.warmup_bars)
    sliced_frame = frame.iloc[slice_start_index:].copy()
    sliced_frame.attrs["symbol"] = config.symbol
    adjusted_trading_start = max(0, trading_start_index - slice_start_index)
    engine = BacktestEngine(broker=BrokerSimulator(initial_cash=initial_cash))
    return engine.run(
        strategy,
        sliced_frame,
        config,
        warmup_bars=0,
        trading_start_index=adjusted_trading_start,
    )


def _expand_grid(parameter_grid: dict[str, list[Any]]) -> list[dict[str, Any]]:
    if not parameter_grid:
        return [{}]
    keys = list(parameter_grid.keys())
    values = [parameter_grid[key] for key in keys]
    return [dict(zip(keys, combo, strict=True)) for combo in product(*values)]


def _rank_trials(trials: list[OptimizationTrial]) -> None:
    trials.sort(
        key=lambda trial: (
            trial.summary.total_return_pct,
            -trial.summary.max_drawdown_pct,
            -trial.summary.fees_paid,
        ),
        reverse=True,
    )
    for index, trial in enumerate(trials, start=1):
        trial.rank = index


def _sample_parameter_combinations(
    parameter_space: dict[str, list[Any]],
    *,
    max_trials: int,
    rng: random.Random,
) -> list[dict[str, Any]]:
    if max_trials <= 0:
        raise ValueError("max_trials must be positive")
    for key, values in parameter_space.items():
        if not values:
            raise ValueError(f"parameter space for {key} cannot be empty")
    keys = list(parameter_space.keys())
    return [{key: rng.choice(parameter_space[key]) for key in keys} for _ in range(max_trials)]


def render_optimization_leaderboard(result: OptimizationResult, limit: int = 10) -> str:
    lines = ["调参结果排行榜", "排名\t周期\t总收益%\t最大回撤%\t交易次数\t参数"]
    for trial in result.trials[:limit]:
        lines.append(
            f"{trial.rank}\t{trial.timeframe}\t{trial.summary.total_return_pct:.4f}\t"
            f"{trial.summary.max_drawdown_pct:.4f}\t{trial.summary.trade_count}\t"
            f"{render_grouped_parameters(trial.parameters, inline=True)}"
        )
    return "\n".join(lines)


def render_grouped_parameters(parameters: dict[str, Any], *, inline: bool = False) -> str:
    strategy_parameters, trade_management_parameters = split_optimization_parameters(parameters)
    if inline:
        return f"strategy={strategy_parameters}, trade_management={trade_management_parameters}"
    return "\n".join(
        [
            f"策略参数：{strategy_parameters}",
            f"交易管理参数：{trade_management_parameters}",
        ]
    )


def render_optimization_best_summary(result: OptimizationResult) -> str:
    best = result.best
    if best is None:
        return "未产生有效调参结果。"
    lines = [
        "最优结果摘要",
        f"最优周期：{best.timeframe}",
        render_grouped_parameters(best.parameters),
        f"最优总收益：{best.summary.total_return_pct:.4f}%",
        f"最优最大回撤：{best.summary.max_drawdown_pct:.4f}%",
        f"交易次数：{best.summary.trade_count}",
    ]
    return "\n".join(lines)


def render_optimization_diagnosis(result: OptimizationResult) -> str:
    best = result.best
    if best is None:
        return "诊断：本次调参没有产生有效结果，先检查数据范围、参数空间和策略基本逻辑。"

    strength = "收益为正" if best.summary.total_return_pct > 0 else "收益仍为负"
    drawdown = (
        "回撤可控"
        if best.summary.max_drawdown_pct < 20
        else "回撤偏大"
    )
    trade_activity = (
        "交易频率偏低"
        if best.summary.trade_count < 5
        else "交易频率尚可"
    )
    bottleneck = _diagnose_bottleneck(best.summary)
    return (
        f"诊断：当前最优组合{strength}，{drawdown}，{trade_activity}。"
        f"主要瓶颈是{bottleneck}。"
    )


def render_layer_comparison(previous: OptimizationTrial, current: OptimizationTrial) -> str:
    return "\n".join(
        [
            "分层对比",
            f"收益变化：{current.summary.total_return_pct - previous.summary.total_return_pct:+.4f}%",
            f"回撤变化：{current.summary.max_drawdown_pct - previous.summary.max_drawdown_pct:+.4f}%",
            f"交易次数变化：{current.summary.trade_count - previous.summary.trade_count:+d}",
            f"第二层是否提升：{'是' if current.summary.total_return_pct > previous.summary.total_return_pct else '否'}",
        ]
    )


def _diagnose_bottleneck(summary: BacktestSummary) -> str:
    if summary.total_return_pct <= 0:
        return "策略逻辑还没有形成正向优势"
    if summary.max_drawdown_pct >= 20:
        return "风险控制不足，回撤压不住"
    if summary.trade_count < 5:
        return "样本内成交次数偏少，稳定性还不够"
    return "参数空间还可以继续围绕当前最优区域细化"

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import pandas as pd

from qporter_lite.backtest.metrics import calculate_summary
from qporter_lite.core.models import StrategyRuntimeConfig
from qporter_lite.optimize.runner import (
    OptimizationResult,
    OptimizationTrial,
    _rank_trials,
    _run_backtest_with_window,
    split_optimization_parameters,
)
from qporter_lite.strategy import build_strategy

try:
    import optuna
except ImportError:  # pragma: no cover - optional dependency path
    optuna = None


def run_timeframe_optuna_search(
    *,
    strategy_id: str,
    data_by_timeframe: dict[str, pd.DataFrame],
    base_config: StrategyRuntimeConfig,
    parameter_space: dict[str, list[Any]],
    n_trials: int,
    lookback_days: int = 365,
    initial_cash: float = 10_000.0,
    progress_callback: Callable[[int, int], None] | None = None,
) -> OptimizationResult:
    if optuna is None:
        raise RuntimeError("Optuna 未安装。请安装可选依赖：pip install -e '.[optimize]'")

    completed_trials: list[OptimizationTrial] = []

    def objective(trial: "optuna.Trial") -> float:
        timeframe = trial.suggest_categorical("timeframe", list(parameter_space["timeframe"]))
        chosen_parameters: dict[str, Any] = {}
        for name, values in parameter_space.items():
            if name == "timeframe":
                continue
            chosen_parameters[name] = trial.suggest_categorical(name, list(values))
        strategy_parameters, trade_management_parameters = split_optimization_parameters(chosen_parameters)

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
            frame=data_by_timeframe[timeframe],
            lookback_days=lookback_days,
            initial_cash=initial_cash,
        )
        summary = calculate_summary(run_result, initial_cash=initial_cash)
        completed_trials.append(
            OptimizationTrial(
                rank=0,
                timeframe=timeframe,
                parameters=chosen_parameters,
                summary=summary,
            )
        )
        if progress_callback is not None:
            progress_callback(len(completed_trials), n_trials)
        return summary.total_return_pct

    study = optuna.create_study(direction="maximize")
    study.optimize(objective, n_trials=n_trials)
    _rank_trials(completed_trials)
    return OptimizationResult(strategy_id=strategy_id, trials=completed_trials)

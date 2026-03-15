from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.metrics import calculate_summary
from qporter_lite.core.models import StrategyRuntimeConfig
from qporter_lite.optimize.grid_search import GridSearchResult, GridSearchTrial


def run_random_search(
    *,
    strategy_factory: callable,
    data: pd.DataFrame,
    base_config: StrategyRuntimeConfig,
    parameter_space: dict[str, list[Any]],
    max_trials: int,
    initial_cash: float = 10_000.0,
    seed: int | None = None,
) -> GridSearchResult:
    rng = random.Random(seed)
    sampled_combinations = _sample_parameter_combinations(parameter_space, max_trials=max_trials, rng=rng)
    trials: list[GridSearchTrial] = []
    for parameters in sampled_combinations:
        config = replace(
            base_config,
            parameters={**base_config.parameters, **parameters},
        )
        engine = BacktestEngine(
            broker=BrokerSimulator(initial_cash=initial_cash, fee_rate=0.0, slippage_bps=0.0)
        )
        strategy = strategy_factory(config.parameters)
        run_result = engine.run(strategy, data, config, warmup_bars=0)
        summary = calculate_summary(run_result, initial_cash=initial_cash)
        trials.append(GridSearchTrial(rank=0, parameters=parameters, summary=summary))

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
    return GridSearchResult(strategy_id=base_config.strategy_id, trials=trials)


def _sample_parameter_combinations(
    parameter_space: dict[str, list[Any]],
    *,
    max_trials: int,
    rng: random.Random,
) -> list[dict[str, Any]]:
    if max_trials <= 0:
        raise ValueError("max_trials must be positive")
    combinations: list[dict[str, Any]] = []
    for key, values in parameter_space.items():
        if not values:
            raise ValueError(f"parameter space for {key} cannot be empty")
    keys = list(parameter_space.keys())
    for _ in range(max_trials):
        combinations.append({key: rng.choice(parameter_space[key]) for key in keys})
    return combinations


def format_leaderboard(result: GridSearchResult, limit: int = 5) -> str:
    lines = ["rank\treturn_pct\tmax_dd_pct\ttrades\tparameters"]
    for trial in result.trials[:limit]:
        lines.append(
            f"{trial.rank}\t{trial.summary.total_return_pct:.4f}\t"
            f"{trial.summary.max_drawdown_pct:.4f}\t{trial.summary.trade_count}\t{trial.parameters}"
        )
    return "\n".join(lines)

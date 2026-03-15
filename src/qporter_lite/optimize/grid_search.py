from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Any

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.metrics import BacktestSummary, calculate_summary
from qporter_lite.core.models import StrategyRuntimeConfig
from qporter_lite.strategy.base import StrategyBase


@dataclass(slots=True)
class GridSearchTrial:
    rank: int
    parameters: dict[str, Any]
    summary: BacktestSummary


@dataclass(slots=True)
class GridSearchResult:
    strategy_id: str
    trials: list[GridSearchTrial] = field(default_factory=list)

    @property
    def best(self) -> GridSearchTrial | None:
        return self.trials[0] if self.trials else None


def run_grid_search(
    *,
    strategy_factory: callable,
    data: pd.DataFrame,
    base_config: StrategyRuntimeConfig,
    parameter_grid: dict[str, list[Any]],
    initial_cash: float = 10_000.0,
) -> GridSearchResult:
    combinations = list(_expand_grid(parameter_grid))
    ranked_trials: list[GridSearchTrial] = []

    for parameters in combinations:
        config = StrategyRuntimeConfig(
            strategy_id=base_config.strategy_id,
            symbol=base_config.symbol,
            timeframe=base_config.timeframe,
            mode=base_config.mode,
            parameters={**base_config.parameters, **parameters},
            risk=dict(base_config.risk),
        )
        engine = BacktestEngine(
            broker=BrokerSimulator(initial_cash=initial_cash, fee_rate=0.0, slippage_bps=0.0)
        )
        strategy: StrategyBase = strategy_factory(config.parameters)
        run_result = engine.run(strategy, data, config, warmup_bars=0)
        summary = calculate_summary(run_result, initial_cash=initial_cash)
        ranked_trials.append(GridSearchTrial(rank=0, parameters=parameters, summary=summary))

    ranked_trials.sort(
        key=lambda trial: (
            trial.summary.total_return_pct,
            -trial.summary.max_drawdown_pct,
            -trial.summary.fees_paid,
        ),
        reverse=True,
    )
    for index, trial in enumerate(ranked_trials, start=1):
        trial.rank = index

    return GridSearchResult(strategy_id=base_config.strategy_id, trials=ranked_trials)


def _expand_grid(parameter_grid: dict[str, list[Any]]) -> list[dict[str, Any]]:
    if not parameter_grid:
        return [{}]
    keys = list(parameter_grid.keys())
    value_sets = [parameter_grid[key] for key in keys]
    return [dict(zip(keys, combo, strict=True)) for combo in product(*value_sets)]

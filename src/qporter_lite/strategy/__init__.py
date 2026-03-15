"""Strategy implementations and shared abstractions."""

from qporter_lite.strategy.donchian_breakout import DonchianBreakoutStrategy
from qporter_lite.strategy.sma_cross import SmaCrossStrategy


def build_strategy(strategy_id: str, config=None):
    registry = {
        "sma_cross": SmaCrossStrategy,
        "donchian_breakout": DonchianBreakoutStrategy,
    }
    strategy_cls = registry.get(strategy_id)
    if strategy_cls is None:
        raise ValueError(f"Unsupported strategy: {strategy_id}")
    strategy = strategy_cls()
    if config is not None:
        strategy.configure(config)
    return strategy

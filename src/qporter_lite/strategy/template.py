from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from qporter_lite.core.enums import OrderType, SignalSide
from qporter_lite.core.models import (
    AccountSnapshot,
    OrderIntent,
    PositionSnapshot,
    SignalEvent,
    StrategyRuntimeConfig,
)
from qporter_lite.strategy.base import StrategyBase


class TemplateStrategy(StrategyBase):
    strategy_id = "template"
    warmup_bars = 20

    def __init__(self) -> None:
        self.quantity = 0.001
        self.signal_window = 20

    def configure(self, config: StrategyRuntimeConfig) -> None:
        self.quantity = float(config.parameters.get("quantity", 0.001))
        self.signal_window = int(config.parameters.get("signal_window", 20))
        self.warmup_bars = max(self.signal_window, 1)

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if len(data) < self.signal_window:
            return []

        close = float(data.iloc[-1]["close"])
        rolling_mean = float(data["close"].rolling(window=self.signal_window).mean().iloc[-1])
        if position is None and close > rolling_mean:
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),
                    side=SignalSide.LONG,
                    timestamp=datetime.now(tz=UTC),
                    reason="close_above_signal_window_mean",
                    metadata={
                        "close": close,
                        "signal_window": self.signal_window,
                        "rolling_mean": rolling_mean,
                    },
                )
            ]
        return []

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=self.quantity,
                metadata={
                    "signal_reason": signal.reason,
                    "signal_metadata": dict(signal.metadata),
                },
            )
            for signal in signals
        ]

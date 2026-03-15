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


class SmaCrossStrategy(StrategyBase):
    strategy_id = "sma_cross"
    warmup_bars = 60

    def __init__(self) -> None:
        self.fast_window = 20
        self.slow_window = 60

    def configure(self, config: StrategyRuntimeConfig) -> None:
        self.fast_window = int(config.parameters.get("fast_window", 20))
        self.slow_window = int(config.parameters.get("slow_window", 60))
        self.warmup_bars = self.slow_window

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if len(data) < self.slow_window:
            return []
        fast_series = data["close"].rolling(window=self.fast_window).mean()
        slow_series = data["close"].rolling(window=self.slow_window).mean()
        fast_now = fast_series.iloc[-1]
        slow_now = slow_series.iloc[-1]
        fast_prev = fast_series.iloc[-2]
        slow_prev = slow_series.iloc[-2]
        if fast_prev <= slow_prev and fast_now > slow_now:
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),
                    side=SignalSide.LONG,
                    timestamp=datetime.now(tz=UTC),
                    reason="fast_sma_crossed_above_slow_sma",
                )
            ]
        if fast_prev >= slow_prev and fast_now < slow_now:
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),
                    side=SignalSide.SHORT,
                    timestamp=datetime.now(tz=UTC),
                    reason="fast_sma_crossed_below_slow_sma",
                )
            ]
        return []

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        quantity = float(config.parameters.get("quantity", 0.001))
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=quantity,
                metadata={"signal_reason": signal.reason},
            )
            for signal in signals
        ]

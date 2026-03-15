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


class DonchianBreakoutStrategy(StrategyBase):
    strategy_id = "donchian_breakout"
    warmup_bars = 21

    def __init__(self) -> None:
        self.window = 20

    def configure(self, config: StrategyRuntimeConfig) -> None:
        self.window = int(config.parameters.get("window", 20))
        self.warmup_bars = self.window + 1

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if len(data) < self.window + 1:
            return []
        channel_high = data["high"].rolling(window=self.window).max().iloc[-2]
        channel_low = data["low"].rolling(window=self.window).min().iloc[-2]
        close = data["close"].iloc[-1]
        if close > channel_high:
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),
                    side=SignalSide.LONG,
                    timestamp=datetime.now(tz=UTC),
                    reason="close_broke_above_donchian_high",
                )
            ]
        if close < channel_low:
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),
                    side=SignalSide.SHORT,
                    timestamp=datetime.now(tz=UTC),
                    reason="close_broke_below_donchian_low",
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

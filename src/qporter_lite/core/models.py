from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide


def generate_run_id(prefix: str = "run") -> str:
    stamp = datetime.now(tz=UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}_{stamp}_{uuid4().hex[:8]}"


@dataclass(slots=True)
class PositionSnapshot:
    symbol: str
    side: SignalSide
    quantity: float
    entry_price: float | None = None
    entry_bar_index: int | None = None


@dataclass(slots=True)
class AccountSnapshot:
    balance: float
    equity: float
    leverage: float | None = None


@dataclass(slots=True)
class SignalEvent:
    strategy_id: str
    symbol: str
    side: SignalSide
    timestamp: datetime
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class OrderIntent:
    strategy_id: str
    symbol: str
    side: SignalSide
    order_type: OrderType
    quantity: float
    limit_price: float | None = None
    stop_price: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StrategyRuntimeConfig:
    strategy_id: str
    symbol: str
    timeframe: str
    mode: RuntimeMode
    parameters: dict[str, Any] = field(default_factory=dict)
    risk: dict[str, Any] = field(default_factory=dict)
    trade_management: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class AppContext:
    root_dir: Path
    config_dir: Path
    artifacts_dir: Path
    logs_dir: Path

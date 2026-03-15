from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide


@dataclass(slots=True)
class ExecutionOrder:
    symbol: str
    side: SignalSide
    order_type: OrderType
    quantity: float
    price: float | None = None
    stop_price: float | None = None
    client_order_id: str | None = None
    exchange_order_id: str | None = None
    status: str = "pending"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExecutionPosition:
    symbol: str
    side: SignalSide
    quantity: float
    entry_price: float | None
    leverage: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExecutionAccount:
    balance: float
    equity: float
    available_balance: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExecutionContext:
    mode: RuntimeMode
    read_only: bool
    exchange_id: str
    symbol: str


class ExecutionAdapter(Protocol):
    exchange_id: str

    def normalize_order(self, payload: dict[str, Any]) -> ExecutionOrder:
        ...

    def normalize_position(self, payload: dict[str, Any]) -> ExecutionPosition:
        ...

    def normalize_account(self, payload: dict[str, Any]) -> ExecutionAccount:
        ...

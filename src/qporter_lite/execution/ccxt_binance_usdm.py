from __future__ import annotations

from typing import Any

from qporter_lite.core.enums import OrderType, SignalSide
from qporter_lite.execution.base import ExecutionAccount, ExecutionOrder, ExecutionPosition


class CcxtBinanceUsdmAdapter:
    exchange_id = "binance_usdm"

    def normalize_order(self, payload: dict[str, Any]) -> ExecutionOrder:
        side = SignalSide.LONG if str(payload.get("side", "")).upper() == "BUY" else SignalSide.SHORT
        order_type = _normalize_order_type(payload.get("type", "market"))
        return ExecutionOrder(
            symbol=str(payload.get("symbol", "")),
            side=side,
            order_type=order_type,
            quantity=float(payload.get("amount", payload.get("origQty", 0.0))),
            price=_optional_float(payload.get("price")),
            stop_price=_optional_float(payload.get("stopPrice")),
            client_order_id=payload.get("clientOrderId"),
            exchange_order_id=str(payload.get("id", payload.get("orderId")))
            if payload.get("id", payload.get("orderId")) is not None
            else None,
            status=str(payload.get("status", "unknown")).lower(),
            extra={
                "raw_side": payload.get("side"),
                "raw_type": payload.get("type"),
                "info": payload.get("info", {}),
            },
        )

    def normalize_position(self, payload: dict[str, Any]) -> ExecutionPosition:
        contracts = float(payload.get("contracts", payload.get("positionAmt", 0.0)))
        side = SignalSide.LONG if contracts >= 0 else SignalSide.SHORT
        return ExecutionPosition(
            symbol=str(payload.get("symbol", "")),
            side=side,
            quantity=abs(contracts),
            entry_price=_optional_float(payload.get("entryPrice")),
            leverage=_optional_float(payload.get("leverage")),
            extra={"info": payload.get("info", {})},
        )

    def normalize_account(self, payload: dict[str, Any]) -> ExecutionAccount:
        return ExecutionAccount(
            balance=float(payload.get("totalWalletBalance", payload.get("balance", 0.0))),
            equity=float(payload.get("totalMarginBalance", payload.get("equity", 0.0))),
            available_balance=_optional_float(payload.get("availableBalance")),
            extra={"info": payload.get("info", {})},
        )


def _optional_float(value: Any) -> float | None:
    if value in (None, "", "None"):
        return None
    return float(value)


def _normalize_order_type(value: Any) -> OrderType:
    normalized = str(value).lower()
    if normalized == "limit":
        return OrderType.LIMIT
    if normalized == "stop":
        return OrderType.STOP
    return OrderType.MARKET

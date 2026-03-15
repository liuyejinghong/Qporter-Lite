from __future__ import annotations

import json
import os
from dataclasses import dataclass

from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide
from qporter_lite.core.models import OrderIntent
from qporter_lite.execution.base import (
    ExecutionAccount,
    ExecutionContext,
    ExecutionOrder,
    ExecutionPosition,
)
from qporter_lite.execution.ccxt_binance_usdm import CcxtBinanceUsdmAdapter
from qporter_lite.execution.client import ExecutionClient, build_default_live_client
from qporter_lite.execution.emergency import LiveSafetyRequest, evaluate_live_safety


@dataclass(slots=True)
class LiveExecutionResult:
    accepted: bool
    order: ExecutionOrder | None
    message: str


@dataclass(slots=True)
class LiveStatusSnapshot:
    context: ExecutionContext
    credentials_ok: bool
    missing_credentials: list[str]
    snapshot_source: str
    account: ExecutionAccount | None
    positions: list[ExecutionPosition]
    open_orders: list[ExecutionOrder]
    warnings: list[str]
    errors: list[str]


@dataclass(slots=True)
class LiveHealthcheckResult:
    ok: bool
    checks: list[str]
    snapshot: LiveStatusSnapshot


@dataclass(slots=True)
class LiveCancelResult:
    cancelled_orders: list[ExecutionOrder]
    message: str


@dataclass(slots=True)
class LiveFlattenResult:
    cancelled_orders: list[ExecutionOrder]
    submitted_orders: list[ExecutionOrder]
    message: str


class BinanceLiveExecutor:
    exchange_id: str = "binance_usdm_live"

    def __init__(
        self, *, read_only: bool = True, client: ExecutionClient | None = None
    ) -> None:
        self.read_only: bool = read_only
        self.adapter: CcxtBinanceUsdmAdapter = CcxtBinanceUsdmAdapter()
        self.client: ExecutionClient = client or build_default_live_client()

    def build_context(self, symbol: str) -> ExecutionContext:
        return ExecutionContext(
            mode=RuntimeMode.LIVE,
            read_only=self.read_only,
            exchange_id=self.exchange_id,
            symbol=symbol,
        )

    def validate_credentials(self) -> list[str]:
        missing: list[str] = []
        for key in ("BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET"):
            if not os.getenv(key):
                missing.append(key)
        return missing

    def fetch_account(self) -> ExecutionAccount | None:
        payload = self.client.load_snapshot("").account
        if payload is None:
            return None
        return self.adapter.normalize_account(payload)

    def fetch_positions(self, symbol: str | None = None) -> list[ExecutionPosition]:
        payload = self.client.load_snapshot(symbol or "").positions
        positions = [
            position
            for position in (self.adapter.normalize_position(item) for item in payload)
            if position.quantity > 0
        ]
        if symbol is None:
            return positions
        return [position for position in positions if position.symbol == symbol]

    def fetch_open_orders(self, symbol: str | None = None) -> list[ExecutionOrder]:
        payload = self.client.load_snapshot(symbol or "").orders
        orders = [self.adapter.normalize_order(item) for item in payload]
        filtered = [
            order
            for order in orders
            if order.status not in {"closed", "filled", "canceled", "cancelled"}
        ]
        if symbol is None:
            return filtered
        return [order for order in filtered if order.symbol == symbol]

    def get_status_snapshot(self, symbol: str) -> LiveStatusSnapshot:
        context = self.build_context(symbol)
        missing_credentials = self.validate_credentials()
        warnings: list[str] = []
        errors: list[str] = []
        snapshot_source = "unknown"
        account = None
        positions: list[ExecutionPosition] = []
        open_orders: list[ExecutionOrder] = []
        try:
            payload = self.client.load_snapshot(symbol)
            snapshot_source = payload.source
            warnings.extend(payload.warnings)
            account = (
                None
                if payload.account is None
                else self.adapter.normalize_account(payload.account)
            )
            positions = [
                position
                for position in (
                    self.adapter.normalize_position(item) for item in payload.positions
                )
                if position.symbol == symbol and position.quantity > 0
            ]
            open_orders = [
                order
                for order in (
                    self.adapter.normalize_order(item) for item in payload.orders
                )
                if order.status not in {"closed", "filled", "canceled", "cancelled"}
                and order.symbol == symbol
            ]
        except (ValueError, json.JSONDecodeError, OSError) as exc:
            errors.append(f"snapshot_load_failed:{exc}")
            warnings.append("snapshot_load_failed")
        if account is None:
            warnings.append("account_snapshot_unavailable")
        if not positions:
            warnings.append("no_open_positions")
        if not open_orders:
            warnings.append("no_open_orders")
        return LiveStatusSnapshot(
            context=context,
            credentials_ok=not missing_credentials,
            missing_credentials=missing_credentials,
            snapshot_source=snapshot_source,
            account=account,
            positions=positions,
            open_orders=open_orders,
            warnings=warnings,
            errors=errors,
        )

    def run_healthcheck(self, symbol: str) -> LiveHealthcheckResult:
        snapshot = self.get_status_snapshot(symbol)
        checks = [
            f"credentials: {'ok' if snapshot.credentials_ok else 'missing'}",
            f"read_only: {'on' if self.read_only else 'off'}",
            f"snapshot_source: {snapshot.snapshot_source}",
            f"account_snapshot: {'ok' if snapshot.account is not None else 'missing'}",
            f"open_positions: {len(snapshot.positions)}",
            f"open_orders: {len(snapshot.open_orders)}",
            f"snapshot_errors: {len(snapshot.errors)}",
        ]
        ok = (
            snapshot.credentials_ok
            and snapshot.account is not None
            and not snapshot.errors
        )
        return LiveHealthcheckResult(ok=ok, checks=checks, snapshot=snapshot)

    def submit_order_intent(
        self,
        intent: OrderIntent,
        *,
        live_confirmed: bool = False,
        emergency_stop: bool = False,
        daily_pnl_pct: float = 0.0,
        max_daily_loss_pct: float = 0.05,
    ) -> LiveExecutionResult:
        missing = self.validate_credentials()
        if missing:
            return LiveExecutionResult(
                accepted=False,
                order=None,
                message=f"missing credentials: {', '.join(missing)}",
            )
        safety = evaluate_live_safety(
            LiveSafetyRequest(
                mode=RuntimeMode.LIVE,
                read_only=self.read_only,
                live_confirmed=live_confirmed,
                emergency_stop=emergency_stop,
                daily_pnl_pct=daily_pnl_pct,
                max_daily_loss_pct=max_daily_loss_pct,
            )
        )
        if not safety.allowed:
            return LiveExecutionResult(
                accepted=False,
                order=self._translate_intent(intent, status="blocked"),
                message=f"live safety blocked: {', '.join(safety.reasons)}",
            )
        remote_order = self.client.submit_order(intent)
        if isinstance(remote_order, dict):
            translated = self.adapter.normalize_order(remote_order)
            return LiveExecutionResult(
                accepted=True,
                order=translated,
                message="live order accepted",
            )
        return LiveExecutionResult(
            accepted=True,
            order=self._translate_intent(intent, status="accepted"),
            message="live order accepted",
        )

    def cancel_open_orders(self, symbol: str) -> LiveCancelResult:
        cancelled = [
            self.adapter.normalize_order(item)
            for item in self.client.cancel_open_orders(symbol)
        ]
        return LiveCancelResult(
            cancelled_orders=cancelled,
            message=f"cancelled_open_orders: {len(cancelled)}",
        )

    def flatten_symbol(self, symbol: str) -> LiveFlattenResult:
        cancelled = self.cancel_open_orders(symbol).cancelled_orders
        snapshot = self.get_status_snapshot(symbol)
        submitted: list[ExecutionOrder] = []
        for position in snapshot.positions:
            if position.quantity <= 0:
                continue
            exit_side = (
                SignalSide.SHORT
                if position.side == SignalSide.LONG
                else SignalSide.LONG
            )
            result = self.submit_order_intent(
                OrderIntent(
                    strategy_id="operator_flatten",
                    symbol=position.symbol,
                    side=exit_side,
                    order_type=OrderType.MARKET,
                    quantity=position.quantity,
                    metadata={"reason": "flatten_position"},
                )
            )
            if result.order is not None:
                submitted.append(result.order)
        return LiveFlattenResult(
            cancelled_orders=cancelled,
            submitted_orders=submitted,
            message=f"flatten_submitted_orders: {len(submitted)}",
        )

    def _translate_intent(self, intent: OrderIntent, *, status: str) -> ExecutionOrder:
        return ExecutionOrder(
            symbol=intent.symbol,
            side=intent.side,
            order_type=intent.order_type,
            quantity=intent.quantity,
            price=intent.limit_price,
            stop_price=intent.stop_price,
            status=status,
            extra={
                "mode": RuntimeMode.LIVE.value,
                "client_source": self.client.exchange_id,
            },
        )

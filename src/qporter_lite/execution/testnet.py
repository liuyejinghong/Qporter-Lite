from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide
from qporter_lite.core.models import OrderIntent
from qporter_lite.execution.base import ExecutionAccount, ExecutionContext, ExecutionOrder, ExecutionPosition
from qporter_lite.execution.ccxt_binance_usdm import CcxtBinanceUsdmAdapter
from qporter_lite.execution.client import (
    BinanceTestnetRestExecutionClient,
    EnvSnapshotExecutionClient,
    ExecutionClient,
    FileSnapshotExecutionClient,
)


@dataclass(slots=True)
class TestnetExecutionResult:
    accepted: bool
    order: ExecutionOrder | None
    message: str


@dataclass(slots=True)
class TestnetStatusSnapshot:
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
class TestnetHealthcheckResult:
    ok: bool
    checks: list[str]
    snapshot: TestnetStatusSnapshot


@dataclass(slots=True)
class TestnetCancelResult:
    cancelled_orders: list[ExecutionOrder]
    message: str


@dataclass(slots=True)
class TestnetFlattenResult:
    cancelled_orders: list[ExecutionOrder]
    submitted_orders: list[ExecutionOrder]
    message: str


class BinanceTestnetExecutor:
    exchange_id = "binance_usdm_testnet"

    def __init__(self, *, read_only: bool = False, client: ExecutionClient | None = None) -> None:
        self.read_only = read_only
        self.adapter = CcxtBinanceUsdmAdapter()
        self.client = client or build_default_testnet_client()

    def build_context(self, symbol: str) -> ExecutionContext:
        return ExecutionContext(
            mode=RuntimeMode.TESTNET,
            read_only=self.read_only,
            exchange_id=self.exchange_id,
            symbol=symbol,
        )

    def validate_credentials(self) -> list[str]:
        missing: list[str] = []
        for key in ("BINANCE_TESTNET_API_KEY", "BINANCE_TESTNET_API_SECRET"):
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
            for position in (self.adapter.normalize_position(item) for item in payload if isinstance(item, dict))
            if position.quantity > 0
        ]
        if symbol is None:
            return positions
        return [position for position in positions if position.symbol == symbol]

    def fetch_open_orders(self, symbol: str | None = None) -> list[ExecutionOrder]:
        payload = self.client.load_snapshot(symbol or "").orders
        orders = [self.adapter.normalize_order(item) for item in payload if isinstance(item, dict)]
        filtered = [order for order in orders if order.status not in {"closed", "filled", "canceled", "cancelled"}]
        if symbol is None:
            return filtered
        return [order for order in filtered if order.symbol == symbol]

    def get_status_snapshot(self, symbol: str) -> TestnetStatusSnapshot:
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
            account = None if payload.account is None else self.adapter.normalize_account(payload.account)
            positions = [
                position
                for position in (self.adapter.normalize_position(item) for item in payload.positions)
                if position.symbol == symbol and position.quantity > 0
            ]
            open_orders = [
                order
                for order in (self.adapter.normalize_order(item) for item in payload.orders)
                if order.status not in {"closed", "filled", "canceled", "cancelled"} and order.symbol == symbol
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
        return TestnetStatusSnapshot(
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

    def run_healthcheck(self, symbol: str) -> TestnetHealthcheckResult:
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
        ok = snapshot.credentials_ok and snapshot.account is not None and not snapshot.errors
        return TestnetHealthcheckResult(ok=ok, checks=checks, snapshot=snapshot)

    def submit_order_intent(self, intent: OrderIntent) -> TestnetExecutionResult:
        missing = self.validate_credentials()
        if missing:
            return TestnetExecutionResult(
                accepted=False,
                order=None,
                message=f"missing credentials: {', '.join(missing)}",
            )
        if self.read_only:
            return TestnetExecutionResult(
                accepted=False,
                order=self._translate_intent(intent, status="blocked"),
                message="read-only mode enabled; order submission blocked",
            )
        remote_order = self.client.submit_order(intent)
        if isinstance(remote_order, dict):
            translated = self.adapter.normalize_order(remote_order)
            translated.status = translated.status or "accepted"
            return TestnetExecutionResult(
                accepted=True,
                order=translated,
                message="testnet order accepted for submission",
            )
        return TestnetExecutionResult(
            accepted=True,
            order=self._translate_intent(intent, status="accepted"),
            message="testnet order accepted for submission",
        )

    def cancel_open_orders(self, symbol: str) -> TestnetCancelResult:
        cancelled = [self.adapter.normalize_order(item) for item in self.client.cancel_open_orders(symbol)]
        return TestnetCancelResult(
            cancelled_orders=cancelled,
            message=f"cancelled_open_orders: {len(cancelled)}",
        )

    def flatten_symbol(self, symbol: str) -> TestnetFlattenResult:
        cancelled = self.cancel_open_orders(symbol).cancelled_orders
        snapshot = self.get_status_snapshot(symbol)
        submitted: list[ExecutionOrder] = []
        for position in snapshot.positions:
            if position.quantity <= 0:
                continue
            exit_side = SignalSide.SHORT if position.side == SignalSide.LONG else SignalSide.LONG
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
        return TestnetFlattenResult(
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
            extra={"mode": RuntimeMode.TESTNET.value, "client_source": self.client.exchange_id},
        )


def build_default_testnet_client() -> ExecutionClient:
    snapshot_file = os.getenv("QPORTER_TESTNET_SNAPSHOT_FILE")
    if snapshot_file:
        return FileSnapshotExecutionClient(snapshot_file)
    if os.getenv("QPORTER_TESTNET_REMOTE", "").lower() in {"1", "true", "yes"}:
        return BinanceTestnetRestExecutionClient()
    return EnvSnapshotExecutionClient()

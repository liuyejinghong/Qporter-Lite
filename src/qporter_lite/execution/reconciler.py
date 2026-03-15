from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from qporter_lite.execution.testnet import TestnetStatusSnapshot


@dataclass(slots=True)
class ExecutionState:
    emergency_stop: bool
    last_reconciled_at: str | None
    last_healthcheck_at: str | None
    last_stop_reason: str | None
    details: dict[str, Any]


@dataclass(slots=True)
class TestnetReconcileReport:
    local_open_order_count: int | None
    remote_open_order_count: int
    local_open_position_count: int | None
    remote_open_position_count: int
    local_account_balance: float | None
    remote_account_balance: float | None
    divergences: list[str]
    status: str


def load_execution_state(state_dir: Path) -> ExecutionState:
    state_path = state_dir / "execution_state.json"
    if not state_path.exists():
        return ExecutionState(
            emergency_stop=False,
            last_reconciled_at=None,
            last_healthcheck_at=None,
            last_stop_reason=None,
            details={},
        )
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    return ExecutionState(
        emergency_stop=bool(payload.get("emergency_stop", False)),
        last_reconciled_at=payload.get("last_reconciled_at"),
        last_healthcheck_at=payload.get("last_healthcheck_at"),
        last_stop_reason=payload.get("last_stop_reason"),
        details=payload.get("details", {}),
    )


def save_execution_state(state_dir: Path, state: ExecutionState) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "execution_state.json"
    state_path.write_text(json.dumps(asdict(state), indent=2), encoding="utf-8")
    return state_path


def reconcile_execution_state(
    state_dir: Path, details: dict[str, Any] | None = None
) -> ExecutionState:
    state = load_execution_state(state_dir)
    state.last_reconciled_at = datetime.now(tz=UTC).isoformat()
    if details:
        state.details.update(details)
    save_execution_state(state_dir, state)
    return state


def update_execution_state_details(
    state_dir: Path, details: dict[str, Any] | None = None
) -> ExecutionState:
    state = load_execution_state(state_dir)
    if details:
        state.details.update(details)
    save_execution_state(state_dir, state)
    return state


def reconcile_testnet_snapshot(
    state_dir: Path,
    snapshot: TestnetStatusSnapshot,
    details: dict[str, Any] | None = None,
) -> ExecutionState:
    merged_details = {
        "remote_symbol": snapshot.context.symbol,
        "remote_read_only": snapshot.context.read_only,
        "credentials_ok": snapshot.credentials_ok,
        "snapshot_source": snapshot.snapshot_source,
        "open_order_count": len(snapshot.open_orders),
        "open_position_count": len(snapshot.positions),
        "has_account_snapshot": snapshot.account is not None,
        "account_balance": snapshot.account.balance
        if snapshot.account is not None
        else None,
        "account_equity": snapshot.account.equity
        if snapshot.account is not None
        else None,
        "account_available_balance": snapshot.account.available_balance
        if snapshot.account is not None
        else None,
        "position_symbols": [position.symbol for position in snapshot.positions],
        "position_quantities": {
            position.symbol: position.quantity for position in snapshot.positions
        },
        "open_order_symbols": [order.symbol for order in snapshot.open_orders],
        "open_order_ids": [
            order.exchange_order_id
            or order.client_order_id
            or f"{order.symbol}:{order.status}"
            for order in snapshot.open_orders
        ],
        "warnings": list(snapshot.warnings),
        "errors": list(snapshot.errors),
    }
    report = build_testnet_reconcile_report(load_execution_state(state_dir), snapshot)
    merged_details["reconcile_divergence_count"] = len(report.divergences)
    merged_details["reconcile_status"] = report.status
    if details:
        merged_details.update(details)
    return reconcile_execution_state(state_dir, details=merged_details)


def build_testnet_reconcile_report(
    state: ExecutionState, snapshot: TestnetStatusSnapshot
) -> TestnetReconcileReport:
    local_open_order_count = _optional_int(state.details.get("open_order_count"))
    local_open_position_count = _optional_int(state.details.get("open_position_count"))
    local_account_balance = _optional_float(state.details.get("account_balance"))
    remote_open_order_count = len(snapshot.open_orders)
    remote_open_position_count = len(snapshot.positions)
    remote_account_balance = (
        snapshot.account.balance if snapshot.account is not None else None
    )

    divergences: list[str] = []
    if (
        local_open_order_count is not None
        and local_open_order_count != remote_open_order_count
    ):
        divergences.append(
            f"open_order_count:{local_open_order_count}->{remote_open_order_count}"
        )
    if (
        local_open_position_count is not None
        and local_open_position_count != remote_open_position_count
    ):
        divergences.append(
            f"open_position_count:{local_open_position_count}->{remote_open_position_count}"
        )
    if (
        local_account_balance is not None
        and remote_account_balance is not None
        and abs(local_account_balance - remote_account_balance) > 1e-9
    ):
        divergences.append(
            f"account_balance:{local_account_balance}->{remote_account_balance}"
        )

    local_order_ids = _normalize_string_list(state.details.get("open_order_ids"))
    remote_order_ids = sorted(
        order.exchange_order_id
        or order.client_order_id
        or f"{order.symbol}:{order.status}"
        for order in snapshot.open_orders
    )
    if local_order_ids and local_order_ids != remote_order_ids:
        divergences.append(
            f"open_order_ids:{','.join(local_order_ids)}->{','.join(remote_order_ids)}"
        )

    local_position_quantities = {
        str(symbol): float(quantity)
        for symbol, quantity in (state.details.get("position_quantities") or {}).items()
        if quantity is not None
    }
    remote_position_quantities = {
        position.symbol: position.quantity for position in snapshot.positions
    }
    if (
        local_position_quantities
        and local_position_quantities != remote_position_quantities
    ):
        divergences.append(
            "position_quantities:"
            f"{local_position_quantities}->{remote_position_quantities}"
        )

    return TestnetReconcileReport(
        local_open_order_count=local_open_order_count,
        remote_open_order_count=remote_open_order_count,
        local_open_position_count=local_open_position_count,
        remote_open_position_count=remote_open_position_count,
        local_account_balance=local_account_balance,
        remote_account_balance=remote_account_balance,
        divergences=divergences,
        status="diverged" if divergences else "clean",
    )


def mark_healthcheck(
    state_dir: Path, details: dict[str, Any] | None = None
) -> ExecutionState:
    state = load_execution_state(state_dir)
    state.last_healthcheck_at = datetime.now(tz=UTC).isoformat()
    if details:
        state.details.update(details)
    save_execution_state(state_dir, state)
    return state


def emergency_stop(state_dir: Path, reason: str) -> ExecutionState:
    state = load_execution_state(state_dir)
    state.emergency_stop = True
    state.last_stop_reason = reason
    state.details["stopped_at"] = datetime.now(tz=UTC).isoformat()
    save_execution_state(state_dir, state)
    return state


def load_daily_pnl(
    state_dir: Path, *, now: datetime | None = None
) -> tuple[float, float]:
    """Returns (daily_pnl_pct, daily_starting_equity). Resets at UTC midnight."""
    state = load_execution_state(state_dir)
    reference_now = now or datetime.now(tz=UTC)
    today_str = reference_now.strftime("%Y-%m-%d")
    stored_date = state.details.get("live_daily_pnl_date")
    if stored_date != today_str:
        return 0.0, 0.0
    starting_equity = float(state.details.get("live_daily_starting_equity", 0))
    realized_pnl = float(state.details.get("live_daily_realized_pnl", 0))
    if starting_equity <= 0:
        return 0.0, 0.0
    return realized_pnl / starting_equity, starting_equity


def update_daily_pnl(
    state_dir: Path,
    *,
    current_equity: float,
    realized_pnl_delta: float = 0.0,
    now: datetime | None = None,
) -> ExecutionState:
    """Update daily PnL tracking. Resets if date changed (UTC midnight boundary)."""
    state = load_execution_state(state_dir)
    reference_now = now or datetime.now(tz=UTC)
    today_str = reference_now.strftime("%Y-%m-%d")
    stored_date = state.details.get("live_daily_pnl_date")
    if stored_date != today_str:
        state.details["live_daily_pnl_date"] = today_str
        state.details["live_daily_starting_equity"] = current_equity
        state.details["live_daily_realized_pnl"] = 0.0
    state.details["live_daily_realized_pnl"] = (
        float(state.details.get("live_daily_realized_pnl", 0)) + realized_pnl_delta
    )
    state.details["live_daily_current_equity"] = current_equity
    save_execution_state(state_dir, state)
    return state


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted(str(item) for item in value)


def has_active_reconcile_divergence(state: ExecutionState) -> bool:
    return len(state.details.get("reconcile_divergences", [])) > 0

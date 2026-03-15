# Live Execution Path Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Connect the Binance Live automated execution path end-to-end, mirroring the testnet architecture with mandatory safety gates: explicit live confirmation, emergency stop, daily loss circuit breaker, read-only default, and reconcile checks.

**Architecture:** The live path mirrors testnet's `client → adapter → executor → orchestration → CLI` layering. `BinanceLiveRestExecutionClient` hits `https://fapi.binance.com` with separate `BINANCE_LIVE_API_KEY`/`SECRET` credentials. `BinanceLiveExecutor` wraps the client with `evaluate_live_safety()` on every order submission. Daily PnL tracking in execution state enables the circuit breaker. The existing `CcxtBinanceUsdmAdapter` is reused — Binance production and testnet share the same response format.

**Tech Stack:** Python 3.11, argparse CLI, HMAC-SHA256 signed REST, JSONL logging, Docker Compose

**Key API Difference:** Only the base URL changes. Testnet: `https://demo-fapi.binance.com` → Live: `https://fapi.binance.com`. Same endpoints, same auth, same response format.

---

## Task 1: Add BinanceLiveRestExecutionClient

**Files:**
- Modify: `src/qporter_lite/execution/client.py`

**What:** Add a live REST client class that mirrors `BinanceTestnetRestExecutionClient` with production credentials and URL.

**Implementation:**

Add constant after existing `BINANCE_TESTNET_FAPI_BASE_URL`:

```python
BINANCE_LIVE_FAPI_BASE_URL = "https://fapi.binance.com"
```

Add class after `BinanceTestnetRestExecutionClient` (reuses its structure):

```python
class BinanceLiveRestExecutionClient:
    exchange_id = "binance_usdm_live"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        recv_window: int = 5000,
        timeout: int = 20,
        transport: Callable[[str, str, dict[str, str], bytes | None], Any] | None = None,
        timestamp_provider: Callable[[], int] | None = None,
    ) -> None:
        self.api_key = api_key or os.getenv("BINANCE_LIVE_API_KEY", "")
        self.api_secret = api_secret or os.getenv("BINANCE_LIVE_API_SECRET", "")
        self.base_url = (base_url or os.getenv("QPORTER_LIVE_BASE_URL") or BINANCE_LIVE_FAPI_BASE_URL).rstrip("/")
        self.recv_window = recv_window
        self.timeout = timeout
        self._transport = transport or self._default_transport
        self._timestamp_provider = timestamp_provider or (lambda: int(time.time() * 1000))
```

Methods `load_snapshot`, `submit_order`, `cancel_open_orders`, `_request_signed`, `_default_transport` are **identical** to `BinanceTestnetRestExecutionClient`. The only differences are credential env vars and base URL.

To avoid duplication, extract a shared base class:

```python
class _BinanceRestExecutionClientBase:
    exchange_id: str
    api_key: str
    api_secret: str
    base_url: str
    recv_window: int
    timeout: int
    _transport: Callable
    _timestamp_provider: Callable

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        # (exact copy of current BinanceTestnetRestExecutionClient.load_snapshot)

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        # (exact copy)

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        # (exact copy)

    def _request_signed(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        # (exact copy but error message says exchange_id instead of "binance_testnet")

    def _default_transport(self, method: str, url: str, headers: dict[str, str], body: bytes | None) -> Any:
        # (exact copy)
```

Then both clients become thin wrappers:

```python
class BinanceTestnetRestExecutionClient(_BinanceRestExecutionClientBase):
    exchange_id = "binance_usdm_testnet"

    def __init__(self, *, api_key=None, api_secret=None, base_url=None, recv_window=5000, timeout=20, transport=None, timestamp_provider=None):
        self.api_key = api_key or os.getenv("BINANCE_TESTNET_API_KEY", "")
        self.api_secret = api_secret or os.getenv("BINANCE_TESTNET_API_SECRET", "")
        self.base_url = (base_url or os.getenv("QPORTER_TESTNET_BASE_URL") or BINANCE_TESTNET_FAPI_BASE_URL).rstrip("/")
        self.recv_window = recv_window
        self.timeout = timeout
        self._transport = transport or self._default_transport
        self._timestamp_provider = timestamp_provider or (lambda: int(time.time() * 1000))


class BinanceLiveRestExecutionClient(_BinanceRestExecutionClientBase):
    exchange_id = "binance_usdm_live"

    def __init__(self, *, api_key=None, api_secret=None, base_url=None, recv_window=5000, timeout=20, transport=None, timestamp_provider=None):
        self.api_key = api_key or os.getenv("BINANCE_LIVE_API_KEY", "")
        self.api_secret = api_secret or os.getenv("BINANCE_LIVE_API_SECRET", "")
        self.base_url = (base_url or os.getenv("QPORTER_LIVE_BASE_URL") or BINANCE_LIVE_FAPI_BASE_URL).rstrip("/")
        self.recv_window = recv_window
        self.timeout = timeout
        self._transport = transport or self._default_transport
        self._timestamp_provider = timestamp_provider or (lambda: int(time.time() * 1000))
```

Add `build_default_live_client` function:

```python
def build_default_live_client() -> ExecutionClient:
    snapshot_file = os.getenv("QPORTER_LIVE_SNAPSHOT_FILE")
    if snapshot_file:
        return FileSnapshotExecutionClient(snapshot_file)
    if os.getenv("QPORTER_LIVE_REMOTE", "").lower() in {"1", "true", "yes"}:
        return BinanceLiveRestExecutionClient()
    return EnvSnapshotExecutionClient()
```

**Tests:**

```python
def test_binance_live_client_exchange_id():
    client = BinanceLiveRestExecutionClient(api_key="k", api_secret="s")
    assert client.exchange_id == "binance_usdm_live"
    assert client.base_url == "https://fapi.binance.com"

def test_binance_live_client_custom_url():
    client = BinanceLiveRestExecutionClient(api_key="k", api_secret="s", base_url="https://custom.example.com")
    assert client.base_url == "https://custom.example.com"

def test_build_default_live_client_env(monkeypatch):
    monkeypatch.delenv("QPORTER_LIVE_SNAPSHOT_FILE", raising=False)
    monkeypatch.delenv("QPORTER_LIVE_REMOTE", raising=False)
    client = build_default_live_client()
    assert isinstance(client, EnvSnapshotExecutionClient)

def test_build_default_live_client_remote(monkeypatch):
    monkeypatch.setenv("QPORTER_LIVE_REMOTE", "1")
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "s")
    monkeypatch.delenv("QPORTER_LIVE_SNAPSHOT_FILE", raising=False)
    client = build_default_live_client()
    assert isinstance(client, BinanceLiveRestExecutionClient)
```

**QA:** Verify existing testnet client tests still pass after refactoring to shared base class.

---

## Task 2: Add Daily PnL Tracking to Execution State

**Files:**
- Modify: `src/qporter_lite/execution/reconciler.py`
- Modify: `config/env/live.yaml`
- Modify: `config/base.yaml`

**What:** Add daily PnL tracking functions that persist daily realized PnL in execution state for the circuit breaker. Add `max_daily_loss_pct` to live config.

**Implementation in reconciler.py:**

```python
def load_daily_pnl(state_dir: Path, *, now: datetime | None = None) -> tuple[float, float]:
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
    """Update daily PnL tracking. Resets if date changed."""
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
```

**config/env/live.yaml update:**

```yaml
mode: live
read_only: true
confirm_live: true
risk:
  max_daily_loss_pct: 0.05
```

**config/base.yaml update — add max_daily_loss_pct to risk defaults:**

```yaml
risk:
  max_position_size: 0.01
  max_leverage: 3
  read_only: false
  max_daily_loss_pct: 0.05
```

**Tests:**

```python
def test_load_daily_pnl_empty(tmp_path):
    pnl_pct, equity = load_daily_pnl(tmp_path)
    assert pnl_pct == 0.0
    assert equity == 0.0

def test_update_daily_pnl_new_day(tmp_path):
    now = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    state = update_daily_pnl(tmp_path, current_equity=10000.0, now=now)
    assert state.details["live_daily_pnl_date"] == "2026-03-15"
    assert state.details["live_daily_starting_equity"] == 10000.0
    assert state.details["live_daily_realized_pnl"] == 0.0

def test_update_daily_pnl_accumulates(tmp_path):
    now = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    update_daily_pnl(tmp_path, current_equity=10000.0, now=now)
    update_daily_pnl(tmp_path, current_equity=9900.0, realized_pnl_delta=-100.0, now=now)
    pnl_pct, equity = load_daily_pnl(tmp_path, now=now)
    assert pnl_pct == pytest.approx(-0.01)
    assert equity == 10000.0

def test_update_daily_pnl_resets_on_new_day(tmp_path):
    day1 = datetime(2026, 3, 15, 23, 59, tzinfo=UTC)
    update_daily_pnl(tmp_path, current_equity=10000.0, realized_pnl_delta=-500.0, now=day1)
    day2 = datetime(2026, 3, 16, 0, 1, tzinfo=UTC)
    update_daily_pnl(tmp_path, current_equity=9500.0, now=day2)
    pnl_pct, equity = load_daily_pnl(tmp_path, now=day2)
    assert pnl_pct == 0.0
    assert equity == 9500.0
```

**QA:** Run the new tests. Verify existing reconciler tests still pass.

---

## Task 3: Create BinanceLiveExecutor

**Files:**
- Create: `src/qporter_lite/execution/live.py`

**What:** Live executor mirroring `BinanceTestnetExecutor` but using `RuntimeMode.LIVE`, live credentials, and `evaluate_live_safety()` on every order submission.

**Implementation:**

```python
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
    BinanceLiveRestExecutionClient,
    EnvSnapshotExecutionClient,
    ExecutionClient,
    FileSnapshotExecutionClient,
    build_default_live_client,
)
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
    exchange_id = "binance_usdm_live"

    def __init__(self, *, read_only: bool = True, client: ExecutionClient | None = None) -> None:
        self.read_only = read_only
        self.adapter = CcxtBinanceUsdmAdapter()
        self.client = client or build_default_live_client()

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

    # fetch_account, fetch_positions, fetch_open_orders, get_status_snapshot,
    # run_healthcheck — mirror testnet.py exactly using LiveStatusSnapshot,
    # LiveHealthcheckResult instead of Testnet* equivalents.

    def submit_order_intent(
        self,
        intent: OrderIntent,
        *,
        live_confirmed: bool = False,
        emergency_stop: bool = False,
        daily_pnl_pct: float = 0.0,
        max_daily_loss_pct: float = 0.05,
    ) -> LiveExecutionResult:
        """Submit order with full live safety evaluation."""
        missing = self.validate_credentials()
        if missing:
            return LiveExecutionResult(
                accepted=False, order=None,
                message=f"missing credentials: {', '.join(missing)}",
            )
        safety = evaluate_live_safety(LiveSafetyRequest(
            mode=RuntimeMode.LIVE,
            read_only=self.read_only,
            live_confirmed=live_confirmed,
            emergency_stop=emergency_stop,
            daily_pnl_pct=daily_pnl_pct,
            max_daily_loss_pct=max_daily_loss_pct,
        ))
        if not safety.allowed:
            return LiveExecutionResult(
                accepted=False,
                order=self._translate_intent(intent, status="blocked"),
                message=f"live safety blocked: {', '.join(safety.reasons)}",
            )
        remote_order = self.client.submit_order(intent)
        if isinstance(remote_order, dict):
            translated = self.adapter.normalize_order(remote_order)
            translated.status = translated.status or "accepted"
            return LiveExecutionResult(
                accepted=True, order=translated,
                message="live order accepted for submission",
            )
        return LiveExecutionResult(
            accepted=True,
            order=self._translate_intent(intent, status="accepted"),
            message="live order accepted for submission",
        )

    # cancel_open_orders, flatten_symbol — mirror testnet.py exactly
    # _translate_intent — same as testnet but with RuntimeMode.LIVE
```

**Note:** Methods `fetch_account`, `fetch_positions`, `fetch_open_orders`, `get_status_snapshot`, `run_healthcheck`, `cancel_open_orders`, `flatten_symbol`, `_translate_intent` follow the same pattern as testnet.py. The key difference is `submit_order_intent` includes `evaluate_live_safety()`.

**Tests:**

```python
def test_live_executor_build_context():
    executor = BinanceLiveExecutor(read_only=True, client=StaticExecutionClient())
    context = executor.build_context("BTCUSDT")
    assert context.mode == RuntimeMode.LIVE
    assert context.exchange_id == "binance_usdm_live"

def test_live_executor_blocks_without_confirmation():
    executor = BinanceLiveExecutor(read_only=False, client=StaticExecutionClient(submit_result={"orderId": "123", "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "origQty": "0.01", "status": "NEW"}))
    result = executor.submit_order_intent(
        OrderIntent(strategy_id="test", symbol="BTCUSDT", side=SignalSide.LONG, order_type=OrderType.MARKET, quantity=0.01),
        live_confirmed=False,
    )
    assert not result.accepted
    assert "live_confirmation_missing" in result.message

def test_live_executor_blocks_on_daily_loss():
    executor = BinanceLiveExecutor(read_only=False, client=StaticExecutionClient(submit_result={"orderId": "123", "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "origQty": "0.01", "status": "NEW"}))
    result = executor.submit_order_intent(
        OrderIntent(strategy_id="test", symbol="BTCUSDT", side=SignalSide.LONG, order_type=OrderType.MARKET, quantity=0.01),
        live_confirmed=True, daily_pnl_pct=-0.06, max_daily_loss_pct=0.05,
    )
    assert not result.accepted
    assert "daily_loss_limit_exceeded" in result.message

def test_live_executor_accepts_when_safe():
    executor = BinanceLiveExecutor(read_only=False, client=StaticExecutionClient(submit_result={"orderId": "123", "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "origQty": "0.01", "status": "NEW"}))
    result = executor.submit_order_intent(
        OrderIntent(strategy_id="test", symbol="BTCUSDT", side=SignalSide.LONG, order_type=OrderType.MARKET, quantity=0.01),
        live_confirmed=True, daily_pnl_pct=0.0, max_daily_loss_pct=0.05,
    )
    assert result.accepted
```

**QA:** Run tests. Verify BinanceLiveExecutor correctly blocks without live_confirmed and on daily loss breach.

---

## Task 4: Create Live Auto-Run Orchestration

**Files:**
- Create: `src/qporter_lite/execution/auto_run_live.py`

**What:** `run_live_strategy_once()` mirrors `run_testnet_strategy_once()` but uses `BinanceLiveExecutor`, `evaluate_live_safety()`, and daily PnL tracking.

**Key differences from testnet auto_run:**
1. Uses `RuntimeMode.LIVE` and `BinanceLiveExecutor`
2. Requires `live_confirmed: bool` parameter
3. Passes `daily_pnl_pct` and `max_daily_loss_pct` to executor
4. Updates daily PnL state after execution
5. State keys use `live_` prefix instead of `testnet_`
6. Audit event_types use `live_` prefix

**Implementation:** Mirror `auto_run.py` structure with:

```python
@dataclass(slots=True)
class LiveAutoRunResult:
    run_id: str
    strategy_id: str
    symbol: str
    timeframe: str
    dry_run: bool  # Note: for live, dry_run means read_only executor
    live_confirmed: bool
    snapshot_source: str
    bars_used: int
    signal_count: int
    intent_count: int
    accepted_order_count: int
    blocked_order_count: int
    duplicate_signal_blocked: bool = False
    safety_reasons: list[str] = field(default_factory=list)
    signal_reasons: list[str] = field(default_factory=list)
    execution_messages: list[str] = field(default_factory=list)
    report_path: Path | None = None


def run_live_strategy_once(
    *,
    root_dir: Path,
    config_dir: Path,
    data_dir: Path,
    state_dir: Path,
    strategy_id: str,
    symbol: str | None = None,
    timeframe: str | None = None,
    lookback_bars: int = 300,
    live_confirmed: bool = False,
    max_daily_loss_pct: float = 0.05,
    executor: BinanceLiveExecutor | None = None,
    strategy: StrategyBase | None = None,
) -> LiveAutoRunResult:
    # Same flow as run_testnet_strategy_once but:
    # 1. resolve_strategy_config(config_dir, strategy_id, RuntimeMode.LIVE)
    # 2. BinanceLiveExecutor(read_only=not live_confirmed)
    # 3. load_daily_pnl(state_dir) for daily_pnl_pct
    # 4. executor.submit_order_intent(intent, live_confirmed=..., daily_pnl_pct=..., max_daily_loss_pct=...)
    # 5. update_daily_pnl(state_dir, ...) after execution
    # 6. State keys: auto_live_runs, last_live_*, etc.
```

**Tests:**

```python
def test_run_live_strategy_once_dry_run(tmp_path, ...):
    # Set up minimal data, config, strategy
    result = run_live_strategy_once(
        root_dir=tmp_path, config_dir=..., data_dir=..., state_dir=tmp_path / "state",
        strategy_id="sma_cross", live_confirmed=False,
    )
    assert result.live_confirmed is False
    # Should complete without errors (dry_run mode)

def test_run_live_strategy_once_blocked_without_confirm(tmp_path, ...):
    result = run_live_strategy_once(
        ..., live_confirmed=False,
    )
    assert "live_confirmation_missing" in result.safety_reasons or result.accepted_order_count == 0
```

**QA:** Run tests. Verify live execution blocks without confirmation.

---

## Task 5: Create Live Service Runner

**Files:**
- Modify: `src/qporter_lite/execution/service_runner.py`

**What:** Add `serve_live_strategy()`, `LiveServiceResult`, `render_live_service_summary()` — mirroring testnet service runner with live-specific state keys and safety.

**Implementation:** Add to service_runner.py:

```python
@dataclass(slots=True)
class LiveServiceResult:
    run_id: str
    cycle_count: int
    executed_cycle_count: int
    skipped_cycle_count: int
    blocked_cycle_count: int
    child_run_ids: list[str] = field(default_factory=list)


def serve_live_strategy(
    *,
    root_dir: Path,
    config_dir: Path,
    data_dir: Path,
    state_dir: Path,
    strategy_id: str,
    symbol: str,
    timeframe: str,
    lookback_bars: int,
    poll_seconds: int,
    live_confirmed: bool,
    max_daily_loss_pct: float,
    notify: bool,
    max_cycles: int | None = None,
    fetch_fn=fetch_binance_futures_klines,
    sleep_fn=time.sleep,
    run_once_fn=None,  # defaults to run_live_strategy_once
) -> LiveServiceResult:
    # Same polling loop as serve_testnet_strategy
    # Uses "live_service_*" state keys instead of "testnet_service_*"
    # Passes live_confirmed and max_daily_loss_pct to run_once_fn
```

Add `render_live_service_summary()` mirroring `render_testnet_service_summary()`.

**Tests:**

```python
def test_serve_live_strategy_skips_same_bar(tmp_path, ...):
    # Same test pattern as testnet service tests
    result = serve_live_strategy(..., max_cycles=2, live_confirmed=False)
    assert result.skipped_cycle_count >= 0
```

**QA:** Run tests.

---

## Task 6: Add Live Runtime Status

**Files:**
- Modify: `src/qporter_lite/services/runtime_status.py`

**What:** Add `summarize_live_service()` mirroring `summarize_testnet_service()` with `live_service_*` state keys.

**Implementation:**

```python
def summarize_live_service(details: dict[str, Any], *, now: datetime | None = None) -> dict[str, str]:
    health = assess_runtime_health(
        last_seen_at=_optional_string(details.get("live_service_last_seen_at")),
        stale_after=_optional_int(details.get("live_service_stale_after_seconds")),
        degraded=_optional_string(details.get("live_service_status")) == "degraded",
        now=now,
    )
    return {
        "health": health,
        "status": _optional_string(details.get("live_service_status")) or "unknown",
        "run_id": _optional_string(details.get("live_service_run_id")) or "none",
        "last_seen_at": _optional_string(details.get("live_service_last_seen_at")) or "never",
        "last_executed_at": _optional_string(details.get("live_service_last_executed_at")) or "never",
        "last_error": _optional_string(details.get("live_service_last_error")) or "none",
    }
```

**QA:** Run tests.

---

## Task 7: Wire Live CLI Commands

**Files:**
- Modify: `src/qporter_lite/cli.py`

**What:** Add CLI commands: `exec live`, `exec live-loop`, `exec serve-live`, `exec live-status`, `exec live-healthcheck`, `exec live-reconcile`, `exec live-cancel`, `exec live-flatten`, `exec live-order`.

**CLI argument patterns** mirror testnet equivalents with additional `--confirm-live` flag:

Parser additions:

```python
live_parser = exec_sub.add_parser("live")
live_parser.add_argument("strategy_id")
live_parser.add_argument("--symbol", default="BTCUSDT")
live_parser.add_argument("--timeframe")
live_parser.add_argument("--lookback-bars", type=int, default=300)
live_parser.add_argument("--confirm-live", action="store_true")
live_parser.add_argument("--max-daily-loss-pct", type=float, default=0.05)

live_loop_parser = exec_sub.add_parser("live-loop")
# (same args as testnet-loop + --confirm-live + --max-daily-loss-pct)

serve_live_parser = exec_sub.add_parser("serve-live")
# (same args as serve-testnet + --confirm-live + --max-daily-loss-pct)
```

Handler functions: `cmd_exec_live()`, `cmd_exec_live_loop()`, `cmd_exec_serve_live()` — mirror testnet handlers.

Also add `exec live-status`, `exec live-healthcheck`, `exec live-reconcile`, `exec live-cancel`, `exec live-flatten`, `exec live-order` — all using `BinanceLiveExecutor` instead of `BinanceTestnetExecutor`, with live-specific credential checks.

**QA:** Run `qporter exec live sma_cross --symbol BTCUSDT` (without --confirm-live) and verify it blocks with safety reasons. Verify all existing commands still work.

---

## Task 8: Update Docker Deployment

**Files:**
- Modify: `docker-compose.yml`
- Modify: `docker/entrypoint.sh`

**What:** Add `qporter-live` service and `live_runner` mode routing.

**docker-compose.yml additions:**

```yaml
  qporter-live:
    build:
      context: .
      dockerfile: Dockerfile
    container_name: qporter-live
    restart: unless-stopped
    env_file:
      - .env
    environment:
      QPORTER_SERVICE_MODE: live_runner
      QPORTER_LIVE_REMOTE: ${QPORTER_LIVE_REMOTE:-1}
      STRATEGY_ID: ${STRATEGY_ID:-sma_cross}
      SYMBOL: ${SYMBOL:-BTCUSDT}
      TIMEFRAME: ${TIMEFRAME:-1h}
      LOOKBACK_BARS: ${LOOKBACK_BARS:-300}
      POLL_SECONDS: ${POLL_SECONDS:-30}
      MAX_CYCLES: ${MAX_CYCLES:-}
      NOTIFY: ${NOTIFY:-1}
      CONFIRM_LIVE: ${CONFIRM_LIVE:-0}
      MAX_DAILY_LOSS_PCT: ${MAX_DAILY_LOSS_PCT:-0.05}
    volumes:
      - ./data:/app/data
      - ./logs:/app/logs
      - ./state:/app/state
      - ./artifacts:/app/artifacts
    healthcheck:
      test: ["CMD", "python3", "-m", "qporter_lite.cli", "exec", "healthcheck", "--symbol", "BTCUSDT"]
      interval: 60s
      timeout: 20s
      retries: 3
      start_period: 20s
```

**docker/entrypoint.sh additions:**

```bash
elif [ "${QPORTER_SERVICE_MODE}" = "live_runner" ]; then
  set -- python3 -m qporter_lite.cli exec serve-live "${STRATEGY_ID}" \
    --symbol "${SYMBOL}" \
    --timeframe "${TIMEFRAME}" \
    --lookback-bars "${LOOKBACK_BARS}" \
    --poll-seconds "${POLL_SECONDS}" \
    --max-daily-loss-pct "${MAX_DAILY_LOSS_PCT:-0.05}"

  if [ "${NOTIFY}" = "1" ] || [ "${NOTIFY}" = "true" ]; then
    set -- "$@" --notify
  fi

  if [ "${CONFIRM_LIVE}" = "1" ] || [ "${CONFIRM_LIVE}" = "true" ]; then
    set -- "$@" --confirm-live
  fi
```

**QA:** Verify `docker compose config` parses without errors.

---

## Task 9: Update Doctor and Onboard for Live Visibility

**Files:**
- Modify: `src/qporter_lite/services/doctor.py`
- Modify: `src/qporter_lite/services/onboard.py`
- Modify: `src/qporter_lite/cli.py` (cmd_status)

**What:** Surface live service health, live credentials, and daily PnL in doctor, onboard, and status output.

**doctor.py additions:**
- Check `BINANCE_LIVE_API_KEY`, `BINANCE_LIVE_API_SECRET` (already there)
- Add `QPORTER_LIVE_REMOTE` check
- Add live service health summary
- Add live base URL display
- Add daily PnL state display

**onboard.py additions:**
- Add live snapshot mode visibility
- Add live service health
- Add live daily PnL state

**cmd_status additions:**
- Add `live_service_health`, `live_service_run_id`, `live_service_last_seen_at`

**QA:** Run `qporter doctor`, `qporter onboard`, `qporter status` and verify live-related lines appear.

---

## Task 10: Update Documentation

**Files:**
- Modify: `docs/architecture.md`
- Modify: `docs/live_safety.md`
- Modify: `docs/operator_promotion_runbook.md`
- Modify: `docs/quickstart.md`
- Modify: `README.md`
- Modify: `HANDOFF.md`
- Modify: `TASKS.md`

**What:** Update all docs to reflect live execution path availability.

**architecture.md:** Add `execution/live.py` and `execution/auto_run_live.py` to module descriptions. Update CLI structure with live commands. Update "Current boundaries" section.

**live_safety.md:** Expand with actual command examples for live execution.

**operator_promotion_runbook.md:** Update Stage 3 from "readiness gate" to actual runnable commands.

**HANDOFF.md:** Update module shape, current status, and next recommended work.

**TASKS.md:** Add new task entries for live execution implementation.

**QA:** Read each doc and verify consistency with implemented behavior.

---

## Task 11: Add Comprehensive Unit Tests

**Files:**
- Modify: `tests/unit/test_smoke.py`

**What:** Add tests for all new live execution components, mirroring existing testnet test patterns.

**Test categories:**
1. `BinanceLiveRestExecutionClient` — exchange_id, base_url, credential sourcing
2. `build_default_live_client` — env-based client selection
3. `BinanceLiveExecutor` — context, credentials, snapshot, healthcheck, submit_order_intent safety
4. `run_live_strategy_once` — dry-run, blocked without confirm, daily loss breach
5. `serve_live_strategy` — basic cycle, skip same bar
6. `LiveSafetyRequest` integration — all 5 safety gates
7. Daily PnL tracking — new day, accumulation, reset
8. CLI argument parsing — new live commands
9. Mode policy assertions for RuntimeMode.LIVE

**QA:** Run full test suite `pytest -v` and verify all pass including pre-existing 94 tests.

---

## Task 12: Add .env.example Live Variables

**Files:**
- Modify: `.env.example`

**What:** Add live-specific environment variables.

```
BINANCE_LIVE_API_KEY=
BINANCE_LIVE_API_SECRET=
QPORTER_LIVE_REMOTE=0
QPORTER_LIVE_BASE_URL=
CONFIRM_LIVE=0
MAX_DAILY_LOSS_PCT=0.05
```

Note: `BINANCE_LIVE_API_KEY` and `BINANCE_LIVE_API_SECRET` already exist. Add the others.

**QA:** Verify `.env.example` is valid.

---

## Execution Order

Tasks have these dependencies:

```
Task 1 (client) ──────────┐
                           ├── Task 3 (executor) ── Task 4 (auto_run) ── Task 5 (service_runner)
Task 2 (daily PnL) ───────┘                                                      │
                                                                                  ├── Task 7 (CLI)
Task 6 (runtime_status) ─────────────────────────────────────────────────────────┘    │
                                                                                      ├── Task 8 (Docker)
                                                                                      ├── Task 9 (doctor/onboard)
                                                                                      ├── Task 10 (docs)
                                                                                      ├── Task 11 (tests)
                                                                                      └── Task 12 (.env)
```

**Wave 1 (parallel):** Task 1, Task 2, Task 6
**Wave 2 (depends on 1+2):** Task 3
**Wave 3 (depends on 3):** Task 4
**Wave 4 (depends on 4):** Task 5
**Wave 5 (depends on 5+6):** Task 7
**Wave 6 (parallel, depends on 7):** Task 8, Task 9, Task 10, Task 11, Task 12

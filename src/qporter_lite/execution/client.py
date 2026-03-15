from __future__ import annotations

import hashlib
import hmac
import json
import os
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from qporter_lite.core.enums import OrderType, SignalSide
from qporter_lite.core.models import OrderIntent, generate_run_id


BINANCE_TESTNET_FAPI_BASE_URL = "https://demo-fapi.binance.com"
BINANCE_LIVE_FAPI_BASE_URL = "https://fapi.binance.com"


@dataclass(slots=True)
class ExecutionSnapshotPayload:
    source: str
    account: dict[str, Any] | None
    positions: list[dict[str, Any]] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class ExecutionClient(Protocol):
    exchange_id: str

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload: ...

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None: ...

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]: ...


class EnvSnapshotExecutionClient:
    exchange_id = "binance_usdm_testnet"

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        del symbol
        file_path = os.getenv("QPORTER_TESTNET_SNAPSHOT_FILE")
        if file_path:
            return _load_snapshot_file(Path(file_path))
        return ExecutionSnapshotPayload(
            source="env",
            account=_load_json_env_object("QPORTER_TESTNET_ACCOUNT_JSON"),
            positions=_load_json_env_list("QPORTER_TESTNET_POSITIONS_JSON"),
            orders=_load_json_env_list("QPORTER_TESTNET_ORDERS_JSON"),
        )

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        del intent
        return None

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        del symbol
        return []


class FileSnapshotExecutionClient:
    exchange_id = "binance_usdm_testnet"

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        del symbol
        return _load_snapshot_file(self.path)

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        del intent
        return None

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        del symbol
        return []


class StaticExecutionClient:
    exchange_id = "binance_usdm_testnet"

    def __init__(
        self,
        *,
        account: dict[str, Any] | None = None,
        positions: list[dict[str, Any]] | None = None,
        orders: list[dict[str, Any]] | None = None,
        source: str = "static",
        warnings: list[str] | None = None,
        submit_result: dict[str, Any] | None = None,
        cancel_result: list[dict[str, Any]] | None = None,
    ) -> None:
        self.snapshot = ExecutionSnapshotPayload(
            source=source,
            account=account,
            positions=list(positions or []),
            orders=list(orders or []),
            warnings=list(warnings or []),
        )
        self.submit_result = submit_result
        self.cancel_result = list(cancel_result or [])

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        del symbol
        return self.snapshot

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        del intent
        return self.submit_result

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        del symbol
        return list(self.cancel_result)


class RemoteExecutionClient:
    def __init__(
        self,
        *,
        exchange_id: str,
        fetch_account: Callable[[], dict[str, Any] | None],
        fetch_positions: Callable[[str], list[dict[str, Any]] | None],
        fetch_orders: Callable[[str], list[dict[str, Any]] | None],
        submit_order_fn: Callable[[OrderIntent], dict[str, Any] | None] | None = None,
        cancel_open_orders_fn: Callable[[str], list[dict[str, Any]] | None]
        | None = None,
        source_label: str = "remote",
    ) -> None:
        self.exchange_id = exchange_id
        self._fetch_account = fetch_account
        self._fetch_positions = fetch_positions
        self._fetch_orders = fetch_orders
        self._submit_order = submit_order_fn
        self._cancel_open_orders = cancel_open_orders_fn
        self._source_label = source_label

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        account = self._fetch_account()
        positions = self._fetch_positions(symbol) or []
        orders = self._fetch_orders(symbol) or []
        if account is not None and not isinstance(account, dict):
            raise ValueError("remote fetch_account must return an object or None")
        if not isinstance(positions, list):
            raise ValueError("remote fetch_positions must return a list or None")
        if not isinstance(orders, list):
            raise ValueError("remote fetch_orders must return a list or None")
        return ExecutionSnapshotPayload(
            source=self._source_label,
            account=account,
            positions=[item for item in positions if isinstance(item, dict)],
            orders=[item for item in orders if isinstance(item, dict)],
        )

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        if self._submit_order is None:
            return None
        payload = self._submit_order(intent)
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("remote submit_order must return an object or None")
        return payload

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        if self._cancel_open_orders is None:
            return []
        payload = self._cancel_open_orders(symbol) or []
        if not isinstance(payload, list):
            raise ValueError("remote cancel_open_orders must return a list or None")
        return [item for item in payload if isinstance(item, dict)]


class _BinanceRestExecutionClientBase:
    exchange_id = ""
    _http_error_prefix = ""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        recv_window: int = 5000,
        timeout: int = 20,
        transport: Callable[[str, str, dict[str, str], bytes | None], Any]
        | None = None,
        timestamp_provider: Callable[[], int] | None = None,
        api_key_env: str,
        api_secret_env: str,
        base_url_env: str,
        default_base_url: str,
    ) -> None:
        self.api_key = api_key or os.getenv(api_key_env, "")
        self.api_secret = api_secret or os.getenv(api_secret_env, "")
        self.base_url = (
            base_url or os.getenv(base_url_env) or default_base_url
        ).rstrip("/")
        self.recv_window = recv_window
        self.timeout = timeout
        self._transport = transport or self._default_transport
        self._timestamp_provider = timestamp_provider or (
            lambda: int(time.time() * 1000)
        )

    def load_snapshot(self, symbol: str) -> ExecutionSnapshotPayload:
        warnings: list[str] = []
        errors: list[str] = []
        account = self._request_signed("GET", "/fapi/v2/account")
        positions = self._request_signed(
            "GET", "/fapi/v2/positionRisk", {"symbol": symbol}
        )
        orders = self._request_signed("GET", "/fapi/v1/openOrders", {"symbol": symbol})
        if not isinstance(account, dict):
            errors.append("account_payload_invalid")
            account = None
        if not isinstance(positions, list):
            errors.append("positions_payload_invalid")
            positions = []
        if not isinstance(orders, list):
            errors.append("orders_payload_invalid")
            orders = []
        if errors:
            raise ValueError(", ".join(errors))
        return ExecutionSnapshotPayload(
            source=f"remote:{self.base_url}",
            account=account,
            positions=[item for item in positions if isinstance(item, dict)],
            orders=[item for item in orders if isinstance(item, dict)],
            warnings=warnings,
        )

    def submit_order(self, intent: OrderIntent) -> dict[str, Any] | None:
        payload = self._request_signed(
            "POST", "/fapi/v1/order", _build_binance_order_params(intent)
        )
        if payload is not None and not isinstance(payload, dict):
            raise ValueError(
                "binance testnet submit_order must return an object or None"
            )
        return payload

    def cancel_open_orders(self, symbol: str) -> list[dict[str, Any]]:
        payload = self._request_signed(
            "DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}
        )
        if payload is None:
            return []
        if isinstance(payload, dict):
            return [payload]
        if not isinstance(payload, list):
            raise ValueError(
                "binance testnet cancel_open_orders must return a list, object, or None"
            )
        return [item for item in payload if isinstance(item, dict)]

    def _request_signed(
        self, method: str, path: str, params: dict[str, Any] | None = None
    ) -> Any:
        if not self.api_key or not self.api_secret:
            raise ValueError(f"{self.exchange_id} credentials are required")
        query_params = dict(params or {})
        query_params["timestamp"] = self._timestamp_provider()
        query_params["recvWindow"] = self.recv_window
        query_string = urlencode(query_params)
        signature = hmac.new(
            self.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        signed_query = f"{query_string}&signature={signature}"
        url = (
            f"{self.base_url}{path}?{signed_query}"
            if method == "GET"
            else f"{self.base_url}{path}"
        )
        headers = {"X-MBX-APIKEY": self.api_key}
        body = None if method == "GET" else signed_query.encode("utf-8")
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        return self._transport(method, url, headers, body)

    def _default_transport(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
    ) -> Any:
        ssl_context = None
        if os.getenv("QPORTER_ALLOW_INSECURE_SSL", "").lower() in {"1", "true", "yes"}:
            ssl_context = ssl._create_unverified_context()
        request = Request(url, headers=headers, data=body, method=method)
        try:
            with urlopen(
                request, timeout=self.timeout, context=ssl_context
            ) as response:  # noqa: S310
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            error_prefix = self._http_error_prefix or self.exchange_id
            raise ValueError(
                f"{error_prefix}_http_error:{exc.code}:{error_body}"
            ) from exc


class BinanceTestnetRestExecutionClient(_BinanceRestExecutionClientBase):
    exchange_id = "binance_usdm_testnet"
    _http_error_prefix = "binance_testnet"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        recv_window: int = 5000,
        timeout: int = 20,
        transport: Callable[[str, str, dict[str, str], bytes | None], Any]
        | None = None,
        timestamp_provider: Callable[[], int] | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            api_secret=api_secret,
            base_url=base_url,
            recv_window=recv_window,
            timeout=timeout,
            transport=transport,
            timestamp_provider=timestamp_provider,
            api_key_env="BINANCE_TESTNET_API_KEY",
            api_secret_env="BINANCE_TESTNET_API_SECRET",
            base_url_env="QPORTER_TESTNET_BASE_URL",
            default_base_url=BINANCE_TESTNET_FAPI_BASE_URL,
        )


class BinanceLiveRestExecutionClient(_BinanceRestExecutionClientBase):
    exchange_id = "binance_usdm_live"
    _http_error_prefix = "binance_live"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str | None = None,
        recv_window: int = 5000,
        timeout: int = 20,
        transport: Callable[[str, str, dict[str, str], bytes | None], Any]
        | None = None,
        timestamp_provider: Callable[[], int] | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            api_secret=api_secret,
            base_url=base_url,
            recv_window=recv_window,
            timeout=timeout,
            transport=transport,
            timestamp_provider=timestamp_provider,
            api_key_env="BINANCE_LIVE_API_KEY",
            api_secret_env="BINANCE_LIVE_API_SECRET",
            base_url_env="QPORTER_LIVE_BASE_URL",
            default_base_url=BINANCE_LIVE_FAPI_BASE_URL,
        )


def _build_binance_order_params(intent: OrderIntent) -> dict[str, Any]:
    client_order_id = str(
        intent.metadata.get("client_order_id") or generate_run_id("tn")
    )[:36]
    params: dict[str, Any] = {
        "symbol": intent.symbol,
        "side": "BUY" if intent.side == SignalSide.LONG else "SELL",
        "type": _normalize_binance_order_type(intent.order_type),
        "quantity": intent.quantity,
        "newClientOrderId": client_order_id,
    }
    if intent.order_type == OrderType.LIMIT:
        if intent.limit_price is None:
            raise ValueError("limit orders require limit_price")
        params["price"] = intent.limit_price
        params["timeInForce"] = str(intent.metadata.get("time_in_force", "GTC"))
    if intent.order_type == OrderType.STOP:
        if intent.stop_price is None:
            raise ValueError("stop orders require stop_price")
        params["stopPrice"] = intent.stop_price
        params["workingType"] = str(intent.metadata.get("working_type", "MARK_PRICE"))
    return params


def _normalize_binance_order_type(order_type: OrderType) -> str:
    if order_type == OrderType.LIMIT:
        return "LIMIT"
    if order_type == OrderType.STOP:
        return "STOP_MARKET"
    return "MARKET"


def _load_snapshot_file(path: Path) -> ExecutionSnapshotPayload:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("snapshot file must contain an object")
    account = payload.get("account")
    positions = payload.get("positions", [])
    orders = payload.get("orders", [])
    warnings = payload.get("warnings", [])
    if account is not None and not isinstance(account, dict):
        raise ValueError("snapshot file field `account` must be an object or null")
    if not isinstance(positions, list):
        raise ValueError("snapshot file field `positions` must be a list")
    if not isinstance(orders, list):
        raise ValueError("snapshot file field `orders` must be a list")
    if not isinstance(warnings, list):
        raise ValueError("snapshot file field `warnings` must be a list")
    return ExecutionSnapshotPayload(
        source=f"file:{path}",
        account=account,
        positions=[item for item in positions if isinstance(item, dict)],
        orders=[item for item in orders if isinstance(item, dict)],
        warnings=[str(item) for item in warnings],
    )


def _load_json_env_object(name: str) -> dict[str, Any] | None:
    raw = os.getenv(name)
    if not raw:
        return None
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError(f"{name} must decode to an object")
    return payload


def _load_json_env_list(name: str) -> list[dict[str, Any]]:
    raw = os.getenv(name)
    if not raw:
        return []
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError(f"{name} must decode to a list")
    return [item for item in payload if isinstance(item, dict)]


def build_default_live_client() -> ExecutionClient:
    snapshot_file = os.getenv("QPORTER_LIVE_SNAPSHOT_FILE")
    if snapshot_file:
        return FileSnapshotExecutionClient(snapshot_file)
    if os.getenv("QPORTER_LIVE_REMOTE", "").lower() in {"1", "true", "yes"}:
        return BinanceLiveRestExecutionClient()
    return EnvSnapshotExecutionClient()

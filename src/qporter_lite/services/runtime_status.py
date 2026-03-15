from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


DEFAULT_STALE_MULTIPLIER = 3
DEFAULT_MIN_STALE_SECONDS = 90


def iso_now() -> str:
    return datetime.now(tz=UTC).isoformat()


def stale_after_seconds(base_interval_seconds: int | None) -> int:
    normalized = max(int(base_interval_seconds or 0), 1)
    return max(normalized * DEFAULT_STALE_MULTIPLIER, DEFAULT_MIN_STALE_SECONDS)


def assess_runtime_health(
    *,
    last_seen_at: str | None,
    stale_after: int | None,
    degraded: bool = False,
    now: datetime | None = None,
) -> str:
    if not last_seen_at:
        return "unknown"
    observed_at = parse_timestamp(last_seen_at)
    if observed_at is None:
        return "unknown"
    if degraded:
        return "degraded"
    if stale_after is not None:
        reference_now = now or datetime.now(tz=UTC)
        if (reference_now - observed_at).total_seconds() > stale_after:
            return "stale"
    return "ok"


def parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def truthy_flag(value: Any) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def summarize_testnet_service(
    details: dict[str, Any], *, now: datetime | None = None
) -> dict[str, str]:
    health = assess_runtime_health(
        last_seen_at=_optional_string(details.get("testnet_service_last_seen_at")),
        stale_after=_optional_int(details.get("testnet_service_stale_after_seconds")),
        degraded=_optional_string(details.get("testnet_service_status")) == "degraded",
        now=now,
    )
    return {
        "health": health,
        "status": _optional_string(details.get("testnet_service_status")) or "unknown",
        "run_id": _optional_string(details.get("testnet_service_run_id")) or "none",
        "last_seen_at": _optional_string(details.get("testnet_service_last_seen_at"))
        or "never",
        "last_executed_at": _optional_string(
            details.get("testnet_service_last_executed_at")
        )
        or "never",
        "last_error": _optional_string(details.get("testnet_service_last_error"))
        or "none",
    }


def summarize_live_service(
    details: dict[str, Any], *, now: datetime | None = None
) -> dict[str, str]:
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
        "last_seen_at": _optional_string(details.get("live_service_last_seen_at"))
        or "never",
        "last_executed_at": _optional_string(
            details.get("live_service_last_executed_at")
        )
        or "never",
        "last_error": _optional_string(details.get("live_service_last_error"))
        or "none",
    }


def _optional_string(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)

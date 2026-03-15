from __future__ import annotations

import json
import os
import ssl
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode
from urllib.request import urlopen

import pandas as pd

from qporter_lite.data.catalog import CatalogEntry, upsert_catalog_entry


BINANCE_FAPI_URL = "https://fapi.binance.com/fapi/v1/klines"


def build_binance_klines_url(
    *,
    symbol: str,
    interval: str,
    limit: int = 500,
    start_time_ms: int | None = None,
    end_time_ms: int | None = None,
) -> str:
    params: dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": limit}
    if start_time_ms is not None:
        params["startTime"] = start_time_ms
    if end_time_ms is not None:
        params["endTime"] = end_time_ms
    return f"{BINANCE_FAPI_URL}?{urlencode(params)}"


def fetch_binance_futures_klines(
    *,
    symbol: str,
    interval: str,
    limit: int = 500,
    start_time_ms: int | None = None,
    end_time_ms: int | None = None,
) -> pd.DataFrame:
    url = build_binance_klines_url(
        symbol=symbol,
        interval=interval,
        limit=limit,
        start_time_ms=start_time_ms,
        end_time_ms=end_time_ms,
    )
    ssl_context = None
    if os.getenv("QPORTER_ALLOW_INSECURE_SSL", "").lower() in {"1", "true", "yes"}:
        ssl_context = ssl._create_unverified_context()
    with urlopen(url, timeout=20, context=ssl_context) as response:  # noqa: S310
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected Binance payload: {payload}")
    rows = [
        {
            "timestamp": pd.to_datetime(int(item[0]), unit="ms", utc=True),
            "open": float(item[1]),
            "high": float(item[2]),
            "low": float(item[3]),
            "close": float(item[4]),
            "volume": float(item[5]),
            "close_time": pd.to_datetime(int(item[6]), unit="ms", utc=True),
        }
        for item in payload
    ]
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).set_index("timestamp")
    return frame


def fetch_binance_futures_klines_range(
    *,
    symbol: str,
    interval: str,
    start_time_ms: int,
    end_time_ms: int,
    progress_callback: Callable[[int, int], None] | None = None,
) -> pd.DataFrame:
    interval_ms = interval_to_milliseconds(interval)
    cursor = start_time_ms
    chunks: list[pd.DataFrame] = []
    total_span = max(end_time_ms - start_time_ms, 1)
    while cursor <= end_time_ms:
        frame = fetch_binance_futures_klines(
            symbol=symbol,
            interval=interval,
            limit=1500,
            start_time_ms=cursor,
            end_time_ms=end_time_ms,
        )
        if frame.empty:
            break
        chunks.append(frame)
        last_open_ms = int(frame.index[-1].timestamp() * 1000)
        if progress_callback is not None:
            covered = min(max(last_open_ms - start_time_ms, 0), total_span)
            progress_callback(covered, total_span)
        next_cursor = last_open_ms + interval_ms
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(frame) < 1500:
            break
    if progress_callback is not None:
        progress_callback(total_span, total_span)
    if not chunks:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "close_time"])
    combined = pd.concat(chunks).sort_index()
    combined = combined[~combined.index.duplicated(keep="first")]
    return combined


def interval_to_milliseconds(interval: str) -> int:
    unit = interval[-1]
    value = int(interval[:-1])
    if unit == "m":
        return value * 60_000
    if unit == "h":
        return value * 3_600_000
    if unit == "d":
        return value * 86_400_000
    if unit == "w":
        return value * 604_800_000
    raise ValueError(f"Unsupported interval: {interval}")


def write_market_data_csv(data_dir: Path, *, source: str, symbol: str, timeframe: str, frame: pd.DataFrame) -> Path:
    target = data_dir / "raw" / source / symbol / f"{timeframe}.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    output = frame.copy()
    output.index.name = "timestamp"
    output.to_csv(target, index_label="timestamp")
    upsert_catalog_entry(
        data_dir,
        CatalogEntry(
            symbol=symbol,
            timeframe=timeframe,
            source=source,
            path=str(target.relative_to(data_dir)),
            rows=len(frame),
            start_ts=str(frame.index.min()) if not frame.empty else "",
            end_ts=str(frame.index.max()) if not frame.empty else "",
        ),
    )
    return target


def load_market_data_csv(data_dir: Path, *, source: str, symbol: str, timeframe: str) -> pd.DataFrame:
    target = data_dir / "raw" / source / symbol / f"{timeframe}.csv"
    frame = pd.read_csv(target, parse_dates=["timestamp", "close_time"], index_col="timestamp")
    frame.index = pd.to_datetime(frame.index, utc=True)
    return frame

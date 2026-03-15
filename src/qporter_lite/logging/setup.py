from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class LogEvent:
    timestamp: str
    level: str
    event_type: str
    run_id: str
    mode: str
    strategy_id: str
    symbol: str
    message: str
    payload: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        *,
        level: str,
        event_type: str,
        run_id: str,
        mode: str,
        strategy_id: str,
        symbol: str,
        message: str,
        payload: dict[str, Any] | None = None,
    ) -> "LogEvent":
        return cls(
            timestamp=datetime.now(tz=UTC).isoformat(),
            level=level,
            event_type=event_type,
            run_id=run_id,
            mode=mode,
            strategy_id=strategy_id,
            symbol=symbol,
            message=message,
            payload=payload or {},
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=True)


class JsonLineLogger:
    def __init__(self, log_dir: Path, channel: str) -> None:
        self.log_dir = log_dir
        self.channel = channel
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.log_dir / f"{channel}.jsonl"

    def write(self, event: LogEvent) -> Path:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(event.to_json())
            handle.write("\n")
        return self.path

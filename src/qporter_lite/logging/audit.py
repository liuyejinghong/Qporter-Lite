from __future__ import annotations

from pathlib import Path
from typing import Any

from qporter_lite.logging.setup import JsonLineLogger, LogEvent


class AuditLogger:
    def __init__(self, audit_dir: Path) -> None:
        self.logger = JsonLineLogger(audit_dir, "audit")

    def record(
        self,
        *,
        run_id: str,
        mode: str,
        strategy_id: str,
        symbol: str,
        message: str,
        payload: dict[str, Any] | None = None,
        event_type: str = "audit_event",
        level: str = "INFO",
    ) -> Path:
        event = LogEvent.create(
            level=level,
            event_type=event_type,
            run_id=run_id,
            mode=mode,
            strategy_id=strategy_id,
            symbol=symbol,
            message=message,
            payload=payload,
        )
        return self.logger.write(event)

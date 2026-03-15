from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from qporter_lite.core.enums import StrategyStatus


@dataclass(slots=True)
class StrategyManifest:
    strategy_id: str
    strategy_name: str
    display_name: str
    description: str
    tags: list[str] = field(default_factory=list)
    recommended_timeframes: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(tz=UTC).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(tz=UTC).isoformat())
    source_type: str = "built_in"
    status: StrategyStatus = StrategyStatus.ACTIVE
    entry_file: Path | None = None
    config_file: Path | None = None

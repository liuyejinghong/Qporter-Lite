from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import yaml

from qporter_lite.core.enums import StrategyStatus
from qporter_lite.strategy_registry.models import StrategyManifest


def scan_strategy_configs(config_dir: Path) -> list[StrategyManifest]:
    manifests: list[StrategyManifest] = []
    strategy_dir = config_dir / "strategies"
    for path in sorted(strategy_dir.glob("*.yaml")):
        if path.stem == "template":
            continue
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        stat = path.stat()
        entry_file = Path("src/qporter_lite/strategy") / f"{path.stem}.py"
        manifests.append(
            StrategyManifest(
                strategy_id=payload.get("strategy_id", path.stem),
                strategy_name=payload.get("strategy_name", path.stem),
                display_name=payload.get("display_name", path.stem.replace("_", " ").title()),
                description=payload.get("description", f"Strategy config loaded from {path.name}"),
                tags=payload.get("tags", []),
                recommended_timeframes=payload.get("recommended_timeframes", []),
                created_at=payload.get(
                    "created_at",
                    datetime.fromtimestamp(stat.st_ctime, tz=UTC).isoformat(),
                ),
                updated_at=payload.get(
                    "updated_at",
                    datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
                ),
                source_type=payload.get("source_type", "built_in"),
                status=StrategyStatus(payload.get("status", StrategyStatus.ACTIVE.value)),
                config_file=path,
                entry_file=entry_file,
            )
        )
    return manifests

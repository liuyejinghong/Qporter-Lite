from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qporter_lite.core.enums import RuntimeMode


@dataclass(slots=True)
class EnvironmentConfig:
    mode: RuntimeMode
    read_only: bool = False
    confirm_live: bool = True


@dataclass(slots=True)
class ExchangeConfig:
    exchange_id: str
    account_type: str
    base_url: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class StrategyConfigFile:
    path: Path
    raw: dict[str, Any]


@dataclass(slots=True)
class OptimizeConfigSpec:
    default_method: str
    timeframes: list[str]
    lookback_days: int
    random_max_trials: int
    parameter_space: dict[str, list[Any]] = field(default_factory=dict)
    trade_management_parameter_space: dict[str, list[Any]] = field(default_factory=dict)

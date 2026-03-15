from __future__ import annotations

from pathlib import Path
from typing import Any

from qporter_lite.config.loader import load_yaml
from qporter_lite.config.models import OptimizeConfigSpec
from qporter_lite.core.enums import RuntimeMode
from qporter_lite.core.models import StrategyRuntimeConfig

TRADE_MANAGEMENT_FLOAT_FIELDS = frozenset({"stop_loss_pct", "take_profit_pct", "trailing_stop_pct"})
TRADE_MANAGEMENT_POSITIVE_INT_FIELDS = frozenset({"max_holding_bars"})
TRADE_MANAGEMENT_NONNEGATIVE_INT_FIELDS = frozenset({"cooldown_bars"})
TRADE_MANAGEMENT_MIN_ONE_INT_FIELDS = frozenset({"confirm_bars"})
TRADE_MANAGEMENT_FIELDS = (
    TRADE_MANAGEMENT_FLOAT_FIELDS
    | TRADE_MANAGEMENT_POSITIVE_INT_FIELDS
    | TRADE_MANAGEMENT_NONNEGATIVE_INT_FIELDS
    | TRADE_MANAGEMENT_MIN_ONE_INT_FIELDS
)
OPTIMIZE_METHODS = frozenset({"grid", "random", "optuna"})


def merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def validate_trade_management(trade_management: Any) -> dict[str, Any]:
    if trade_management is None:
        return {}
    if not isinstance(trade_management, dict):
        raise ValueError("trade_management must be a mapping")

    unknown_fields = sorted(set(trade_management) - TRADE_MANAGEMENT_FIELDS)
    if unknown_fields:
        raise ValueError(f"Unsupported trade_management fields: {', '.join(unknown_fields)}")

    normalized: dict[str, Any] = {}
    for key, value in trade_management.items():
        if key in TRADE_MANAGEMENT_FLOAT_FIELDS:
            normalized[key] = _normalize_trade_management_float(key, value)
        elif key in TRADE_MANAGEMENT_POSITIVE_INT_FIELDS:
            normalized[key] = _normalize_trade_management_int(key, value, minimum=1)
        elif key in TRADE_MANAGEMENT_NONNEGATIVE_INT_FIELDS:
            normalized[key] = _normalize_trade_management_int(key, value, minimum=0)
        elif key in TRADE_MANAGEMENT_MIN_ONE_INT_FIELDS:
            normalized[key] = _normalize_trade_management_int(key, value, minimum=1)
    return normalized


def load_optimize_config(config_dir: Path, strategy_id: str) -> OptimizeConfigSpec:
    path = config_dir / "strategies" / f"{strategy_id}.yaml"
    payload = load_yaml(path)
    optimize = payload.get("optimize")
    if not isinstance(optimize, dict):
        raise ValueError(f"策略 {strategy_id} 缺少 optimize 配置: {path}")

    default_method = str(optimize.get("default_method", "grid"))
    if default_method not in OPTIMIZE_METHODS:
        raise ValueError(
            f"策略 {strategy_id} 的 optimize.default_method 非法: {default_method!r}; "
            f"允许值: {', '.join(sorted(OPTIMIZE_METHODS))}"
        )

    timeframes = optimize.get("timeframes")
    if not isinstance(timeframes, list) or not timeframes:
        raise ValueError(f"策略 {strategy_id} 的 optimize.timeframes 必须是非空列表: {path}")
    normalized_timeframes = [str(item).strip() for item in timeframes if str(item).strip()]
    if len(normalized_timeframes) != len(timeframes):
        raise ValueError(f"策略 {strategy_id} 的 optimize.timeframes 不能包含空值: {path}")

    lookback_days = _normalize_positive_config_int(
        optimize.get("lookback_days", 365),
        field_name="optimize.lookback_days",
        strategy_id=strategy_id,
        minimum=1,
    )
    random_max_trials = _normalize_positive_config_int(
        optimize.get("random_max_trials", 12),
        field_name="optimize.random_max_trials",
        strategy_id=strategy_id,
        minimum=1,
    )

    strategy_parameter_space = _validate_parameter_space_mapping(
        optimize.get("parameter_space", {}),
        field_name="optimize.parameter_space",
        strategy_id=strategy_id,
    )
    trade_management_parameter_space = _validate_trade_management_parameter_space(
        optimize.get("trade_management_parameter_space", {}),
        strategy_id=strategy_id,
    )

    return OptimizeConfigSpec(
        default_method=default_method,
        timeframes=normalized_timeframes,
        lookback_days=lookback_days,
        random_max_trials=random_max_trials,
        parameter_space=strategy_parameter_space,
        trade_management_parameter_space=trade_management_parameter_space,
    )


def _normalize_trade_management_float(field_name: str, value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"trade_management.{field_name} must be a positive number or null: {value!r}") from exc
    if numeric <= 0:
        raise ValueError(f"trade_management.{field_name} must be > 0: {numeric!r}")
    return numeric


def _normalize_trade_management_int(field_name: str, value: Any, *, minimum: int) -> int | None:
    if value in (None, ""):
        return None
    try:
        numeric = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"trade_management.{field_name} must be an integer >= {minimum} or null: {value!r}") from exc
    if numeric < minimum:
        raise ValueError(f"trade_management.{field_name} must be >= {minimum}: {numeric!r}")
    return numeric


def _normalize_positive_config_int(
    value: Any,
    *,
    field_name: str,
    strategy_id: str,
    minimum: int,
) -> int:
    try:
        numeric = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"策略 {strategy_id} 的 {field_name} 必须是整数且 >= {minimum}: {value!r}"
        ) from exc
    if numeric < minimum:
        raise ValueError(f"策略 {strategy_id} 的 {field_name} 必须 >= {minimum}: {numeric!r}")
    return numeric


def _validate_parameter_space_mapping(
    parameter_space: Any,
    *,
    field_name: str,
    strategy_id: str,
) -> dict[str, list[Any]]:
    if parameter_space is None:
        return {}
    if not isinstance(parameter_space, dict):
        raise ValueError(f"策略 {strategy_id} 的 {field_name} 必须是映射")

    normalized: dict[str, list[Any]] = {}
    for key, values in parameter_space.items():
        key_text = str(key).strip()
        if not key_text:
            raise ValueError(f"策略 {strategy_id} 的 {field_name} 不能包含空参数名")
        normalized[key_text] = _normalize_parameter_space_values(
            values,
            field_name=f"{field_name}.{key_text}",
            strategy_id=strategy_id,
        )
    return normalized


def _normalize_parameter_space_values(
    values: Any,
    *,
    field_name: str,
    strategy_id: str,
) -> list[Any]:
    if not isinstance(values, list) or not values:
        raise ValueError(f"策略 {strategy_id} 的 {field_name} 必须是非空列表")
    normalized = []
    for value in values:
        if isinstance(value, (dict, list, tuple, set)):
            raise ValueError(f"策略 {strategy_id} 的 {field_name} 不能包含嵌套结构: {value!r}")
        normalized.append(value)
    return normalized


def _validate_trade_management_parameter_space(
    parameter_space: Any,
    *,
    strategy_id: str,
) -> dict[str, list[Any]]:
    normalized = _validate_parameter_space_mapping(
        parameter_space,
        field_name="optimize.trade_management_parameter_space",
        strategy_id=strategy_id,
    )
    for key, values in normalized.items():
        normalized[key] = [validate_trade_management({key: value})[key] for value in values]
    return normalized


def resolve_strategy_config(
    config_dir: Path,
    strategy_id: str,
    mode: RuntimeMode = RuntimeMode.BACKTEST,
) -> StrategyRuntimeConfig:
    base_config = load_yaml(config_dir / "base.yaml")
    env_config = load_yaml(config_dir / "env" / f"{mode.value}.yaml")
    strategy_config = load_yaml(config_dir / "strategies" / f"{strategy_id}.yaml")
    merged = merge_dicts(base_config, env_config)
    merged = merge_dicts(merged, strategy_config)
    return StrategyRuntimeConfig(
        strategy_id=strategy_id,
        symbol=merged.get("symbol", "BTCUSDT"),
        timeframe=merged.get("timeframe", "15m"),
        mode=mode,
        parameters=merged.get("parameters", {}),
        risk=merged.get("risk", {}),
        trade_management=validate_trade_management(merged.get("trade_management", {})),
    )

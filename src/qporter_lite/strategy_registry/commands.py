from __future__ import annotations

from pathlib import Path
from datetime import UTC, datetime

import yaml

from qporter_lite.core.enums import StrategyStatus
from qporter_lite.strategy_registry.scanner import scan_strategy_configs


def list_strategies(config_dir: Path) -> list[str]:
    return [manifest.strategy_id for manifest in scan_strategy_configs(config_dir)]


def scaffold_strategy(root_dir: Path, strategy_id: str) -> tuple[Path, Path]:
    config_path = root_dir / "config" / "strategies" / f"{strategy_id}.yaml"
    entry_path = root_dir / "src" / "qporter_lite" / "strategy" / f"{strategy_id}.py"
    if config_path.exists() or entry_path.exists():
        raise FileExistsError(f"Strategy already exists: {strategy_id}")

    config_payload = {
        "strategy_id": strategy_id,
        "strategy_name": strategy_id,
        "display_name": strategy_id.replace("_", " ").title(),
        "description": f"Draft strategy for {strategy_id}.",
        "tags": ["draft"],
        "recommended_timeframes": ["1h", "4h"],
        "created_at": datetime.now(tz=UTC).isoformat(),
        "updated_at": datetime.now(tz=UTC).isoformat(),
        "source_type": "ai_generated",
        "status": StrategyStatus.DRAFT.value,
        "parameters": {
            "quantity": 0.001,
            "signal_window": 20,
        },
        "trade_management": {
            "stop_loss_pct": None,
            "take_profit_pct": None,
            "trailing_stop_pct": None,
            "max_holding_bars": None,
            "cooldown_bars": None,
            "confirm_bars": None,
        },
        "optimize": {
            "default_method": "grid",
            "timeframes": ["1h", "4h"],
            "lookback_days": 365,
            "random_max_trials": 12,
            "parameter_space": {
                "signal_window": [10, 20, 30],
            },
            "trade_management_parameter_space": {
                "confirm_bars": [1, 2],
            },
        },
    }
    config_path.write_text(
        yaml.safe_dump(config_payload, sort_keys=False),
        encoding="utf-8",
    )

    class_name = "".join(part.capitalize() for part in strategy_id.split("_")) + "Strategy"
    entry_path.write_text(
        "\n".join(
            [
                "from __future__ import annotations",
                "",
                "from datetime import UTC, datetime",
                "",
                "import pandas as pd",
                "",
                "from qporter_lite.core.enums import OrderType, SignalSide",
                "from qporter_lite.core.models import (",
                "    AccountSnapshot,",
                "    OrderIntent,",
                "    PositionSnapshot,",
                "    SignalEvent,",
                "    StrategyRuntimeConfig,",
                ")",
                "from qporter_lite.strategy.base import StrategyBase",
                "",
                "",
                f"class {class_name}(StrategyBase):",
                f'    strategy_id = "{strategy_id}"',
                "    warmup_bars = 20",
                "",
                "    def __init__(self) -> None:",
                "        self.quantity = 0.001",
                "        self.signal_window = 20",
                "",
                "    def configure(self, config: StrategyRuntimeConfig) -> None:",
                '        self.quantity = float(config.parameters.get("quantity", 0.001))',
                '        self.signal_window = int(config.parameters.get("signal_window", 20))',
                "        self.warmup_bars = max(self.signal_window, 1)",
                "",
                "    def on_bar(",
                "        self,",
                "        data: pd.DataFrame,",
                "        position: PositionSnapshot | None,",
                "        account: AccountSnapshot | None,",
                "    ) -> list[SignalEvent]:",
                "        if len(data) < self.signal_window:",
                "            return []",
                "",
                '        close = float(data.iloc[-1]["close"])',
                '        rolling_mean = float(data["close"].rolling(window=self.signal_window).mean().iloc[-1])',
                "        if position is None and close > rolling_mean:",
                "            return [",
                "                SignalEvent(",
                "                    strategy_id=self.strategy_id,",
                '                    symbol=str(data.attrs.get("symbol", "BTCUSDT")),',
                "                    side=SignalSide.LONG,",
                "                    timestamp=datetime.now(tz=UTC),",
                '                    reason="close_above_signal_window_mean",',
                "                    metadata={",
                '                        "close": close,',
                '                        "signal_window": self.signal_window,',
                '                        "rolling_mean": rolling_mean,',
                "                    },",
                "                )",
                "            ]",
                "        return []",
                "",
                "    def build_order_intents(",
                "        self,",
                "        signals: list[SignalEvent],",
                "        config: StrategyRuntimeConfig,",
                "    ) -> list[OrderIntent]:",
                "        return [",
                "            OrderIntent(",
                "                strategy_id=self.strategy_id,",
                "                symbol=config.symbol,",
                "                side=signal.side,",
                "                order_type=OrderType.MARKET,",
                "                quantity=self.quantity,",
                "                metadata={",
                '                    "signal_reason": signal.reason,',
                '                    "signal_metadata": dict(signal.metadata),',
                "                },",
                "            )",
                "            for signal in signals",
                "        ]",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return config_path, entry_path


def archive_strategy(config_dir: Path, strategy_id: str) -> Path:
    config_path = config_dir / "strategies" / f"{strategy_id}.yaml"
    if not config_path.exists():
        raise FileNotFoundError(f"Unknown strategy: {strategy_id}")

    payload = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(payload, dict):
        raise ValueError(f"Strategy config must be a mapping: {config_path}")
    payload["status"] = StrategyStatus.ARCHIVED.value
    payload["updated_at"] = datetime.now(tz=UTC).isoformat()
    config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return config_path

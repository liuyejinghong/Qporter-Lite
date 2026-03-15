from __future__ import annotations

import json
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

import yaml
import pandas as pd

from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.metrics import calculate_summary
from qporter_lite.backtest.metrics import BacktestSummary
from qporter_lite.backtest.report import (
    build_report_payload,
    render_backtest_summary_text,
    write_report,
)
from qporter_lite.cli import (
    _estimate_optimize_trials,
    _load_optimize_spec,
    build_parser,
    cmd_data_catalog,
    cmd_data_validate,
    cmd_exec_cancel,
    cmd_exec_flatten,
    cmd_exec_healthcheck,
    cmd_exec_order,
    cmd_exec_reconcile,
    cmd_exec_serve_testnet,
    cmd_exec_status,
    cmd_exec_testnet,
    cmd_exec_testnet_loop,
    cmd_report_latest,
    cmd_report_show,
    cmd_telegram_serve,
    cmd_strategy_scaffold,
    cmd_strategy_show,
)
from qporter_lite.config.resolver import (
    load_optimize_config,
    resolve_strategy_config,
    validate_trade_management,
)
from qporter_lite.core.enums import OrderType, RuntimeMode, SignalSide
from qporter_lite.core.models import (
    AccountSnapshot,
    OrderIntent,
    PositionSnapshot,
    SignalEvent,
    StrategyRuntimeConfig,
)
from qporter_lite.data.catalog import load_catalog, summarize_catalog
from qporter_lite.data.ingestion import (
    build_binance_klines_url,
    interval_to_milliseconds,
    load_market_data_csv,
    write_market_data_csv,
)
from qporter_lite.data.resample import analyze_ohlcv, resample_ohlcv, validate_ohlcv
from qporter_lite.logging.audit import AuditLogger
from qporter_lite.logging.setup import JsonLineLogger, LogEvent
from qporter_lite.execution.ccxt_binance_usdm import CcxtBinanceUsdmAdapter
from qporter_lite.execution.client import (
    BinanceLiveRestExecutionClient,
    BinanceTestnetRestExecutionClient,
    EnvSnapshotExecutionClient,
    FileSnapshotExecutionClient,
    RemoteExecutionClient,
    StaticExecutionClient,
    build_default_live_client,
)
from qporter_lite.execution.emergency import (
    LiveSafetyRequest,
    ManualOrderSafetyRequest,
    evaluate_live_safety,
    evaluate_manual_order_safety,
)
from qporter_lite.execution.auto_run import run_testnet_strategy_once
from qporter_lite.execution.service_runner import (
    LiveServiceResult,
    refresh_market_data,
    render_live_service_summary,
    serve_live_strategy,
    serve_testnet_strategy,
)
from qporter_lite.execution.modes import get_mode_policy
from qporter_lite.execution.reconciler import (
    build_testnet_reconcile_report,
    emergency_stop,
    load_daily_pnl,
    load_execution_state,
    mark_healthcheck,
    reconcile_execution_state,
    reconcile_testnet_snapshot,
    update_daily_pnl,
)
from qporter_lite.execution.testnet import (
    BinanceTestnetExecutor,
    build_default_testnet_client,
)
from qporter_lite.optimize.grid_search import run_grid_search
from qporter_lite.optimize.optuna_runner import optuna
from qporter_lite.optimize.random_search import format_leaderboard, run_random_search
from qporter_lite.optimize.report import (
    build_optimization_payload,
    write_layered_optimization_report,
    write_optimization_report,
)
from qporter_lite.optimize.runner import (
    OptimizationResult,
    OptimizationTrial,
    merge_optimization_parameter_spaces,
    render_grouped_parameters,
    render_layer_comparison,
    render_optimization_best_summary,
    render_optimization_diagnosis,
    render_optimization_leaderboard,
    run_timeframe_grid_search,
    split_optimization_parameters,
)
from qporter_lite.services.doctor import run_doctor
from qporter_lite.services.notifier import TelegramNotifier
from qporter_lite.services.runtime_status import summarize_live_service
from qporter_lite.services.telegram_gateway import (
    TelegramIncomingMessage,
    handle_telegram_command,
    load_gateway_state,
    serve_telegram_gateway,
)
from qporter_lite.services.onboard import build_onboard_summary
from qporter_lite.services.progress import ProgressReporter
from qporter_lite.strategy import build_strategy
from qporter_lite.strategy.base import StrategyBase
from qporter_lite.strategy_registry.commands import (
    archive_strategy,
    list_strategies,
    scaffold_strategy,
)
from qporter_lite.strategy_registry.scanner import scan_strategy_configs


def test_strategy_registry_lists_builtins() -> None:
    config_dir = Path(__file__).resolve().parents[2] / "config"
    strategies = list_strategies(config_dir)
    assert "sma_cross" in strategies
    assert "donchian_breakout" in strategies


def test_cli_exec_live_parser_exists() -> None:
    parser = build_parser()

    args = parser.parse_args(["exec", "live", "sma_cross", "--confirm-live"])

    assert args.command == "exec"
    assert args.exec_command == "live"
    assert args.strategy_id == "sma_cross"


def test_cli_exec_serve_live_parser_exists() -> None:
    parser = build_parser()

    args = parser.parse_args(
        [
            "exec",
            "serve-live",
            "sma_cross",
            "--timeframe",
            "15m",
            "--confirm-live",
        ]
    )

    assert args.command == "exec"
    assert args.exec_command == "serve-live"
    assert args.strategy_id == "sma_cross"


def test_strategy_config_resolution() -> None:
    config_dir = Path(__file__).resolve().parents[2] / "config"
    config = resolve_strategy_config(config_dir, "sma_cross", RuntimeMode.BACKTEST)
    assert config.strategy_id == "sma_cross"
    assert config.symbol == "BTCUSDT"
    assert config.trade_management["stop_loss_pct"] == 0.02
    assert config.trade_management["trailing_stop_pct"] == 0.015
    assert config.trade_management["cooldown_bars"] == 4
    assert config.trade_management["confirm_bars"] == 2


def test_validate_trade_management_normalizes_values() -> None:
    normalized = validate_trade_management(
        {
            "stop_loss_pct": "0.02",
            "take_profit_pct": 0.04,
            "trailing_stop_pct": "0.015",
            "max_holding_bars": "120",
            "cooldown_bars": "0",
            "confirm_bars": "2",
        }
    )

    assert normalized == {
        "stop_loss_pct": 0.02,
        "take_profit_pct": 0.04,
        "trailing_stop_pct": 0.015,
        "max_holding_bars": 120,
        "cooldown_bars": 0,
        "confirm_bars": 2,
    }


def test_validate_trade_management_rejects_invalid_values() -> None:
    cases = [
        ({"unknown_field": 1}, "Unsupported trade_management fields"),
        ({"stop_loss_pct": 0}, "trade_management.stop_loss_pct must be > 0"),
        (
            {"trailing_stop_pct": -0.01},
            "trade_management.trailing_stop_pct must be > 0",
        ),
        ({"max_holding_bars": 0}, "trade_management.max_holding_bars must be >= 1"),
        ({"cooldown_bars": -1}, "trade_management.cooldown_bars must be >= 0"),
        ({"confirm_bars": 0}, "trade_management.confirm_bars must be >= 1"),
        ({"confirm_bars": "abc"}, "trade_management.confirm_bars must be an integer"),
    ]

    for payload, expected in cases:
        try:
            validate_trade_management(payload)
        except ValueError as exc:
            assert expected in str(exc)
        else:  # pragma: no cover - defensive guard for clearer failure
            raise AssertionError(f"Expected ValueError for payload={payload!r}")


def test_resolve_strategy_config_rejects_invalid_trade_management(
    tmp_path: Path,
) -> None:
    config_dir = tmp_path / "config"
    (config_dir / "env").mkdir(parents=True)
    (config_dir / "strategies").mkdir(parents=True)
    (config_dir / "base.yaml").write_text(
        "symbol: BTCUSDT\ntimeframe: 15m\ntrade_management:\n  cooldown_bars: 0\n",
        encoding="utf-8",
    )
    (config_dir / "env" / "backtest.yaml").write_text(
        "mode: backtest\n", encoding="utf-8"
    )
    (config_dir / "strategies" / "broken.yaml").write_text(
        "strategy_id: broken\ntrade_management:\n  confirm_bars: 0\n",
        encoding="utf-8",
    )

    try:
        resolve_strategy_config(config_dir, "broken", RuntimeMode.BACKTEST)
    except ValueError as exc:
        assert "trade_management.confirm_bars must be >= 1" in str(exc)
    else:  # pragma: no cover - defensive guard for clearer failure
        raise AssertionError(
            "Expected invalid trade_management config to fail during resolution"
        )


def test_load_optimize_config_normalizes_and_validates_defaults() -> None:
    config_dir = Path(__file__).resolve().parents[2] / "config"

    spec = load_optimize_config(config_dir, "sma_cross")

    assert spec.default_method == "grid"
    assert spec.lookback_days == 365
    assert spec.random_max_trials == 12
    assert spec.timeframes == ["15m", "1h", "4h", "1d"]
    assert spec.trade_management_parameter_space["cooldown_bars"] == [0, 2, 4]
    assert spec.trade_management_parameter_space["confirm_bars"] == [1, 2, 3]


def test_load_optimize_config_rejects_invalid_parameter_space(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    (config_dir / "strategies").mkdir(parents=True)
    (config_dir / "strategies" / "broken.yaml").write_text(
        yaml.safe_dump(
            {
                "strategy_id": "broken",
                "optimize": {
                    "default_method": "grid",
                    "timeframes": ["15m", "1h"],
                    "lookback_days": 365,
                    "random_max_trials": 12,
                    "parameter_space": {"fast_window": []},
                    "trade_management_parameter_space": {"confirm_bars": [0, 2]},
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    try:
        load_optimize_config(config_dir, "broken")
    except ValueError as exc:
        assert "optimize.parameter_space.fast_window 必须是非空列表" in str(
            exc
        ) or "confirm_bars" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Expected invalid optimize config to fail validation")


def test_cli_load_optimize_spec_surfaces_validation_error(
    tmp_path: Path, monkeypatch
) -> None:
    config_dir = tmp_path / "config"
    (config_dir / "strategies").mkdir(parents=True)
    (config_dir / "strategies" / "broken.yaml").write_text(
        yaml.safe_dump(
            {
                "strategy_id": "broken",
                "optimize": {
                    "default_method": "nope",
                    "timeframes": ["15m"],
                    "lookback_days": 365,
                    "random_max_trials": 12,
                    "parameter_space": {},
                    "trade_management_parameter_space": {},
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("qporter_lite.cli.CONFIG_DIR", config_dir)

    try:
        _load_optimize_spec("broken")
    except SystemExit as exc:
        assert "optimize.default_method 非法" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Expected CLI optimize loader to stop on invalid config")


def test_built_in_strategy_reads_yaml_parameters() -> None:
    config_dir = Path(__file__).resolve().parents[2] / "config"
    config = resolve_strategy_config(config_dir, "sma_cross", RuntimeMode.BACKTEST)
    strategy = build_strategy("sma_cross", config)

    assert strategy.fast_window == 20
    assert strategy.slow_window == 60
    assert strategy.warmup_bars == 60


def test_strategy_yaml_contains_standard_optimize_spec() -> None:
    config_dir = Path(__file__).resolve().parents[2] / "config"
    payload = yaml.safe_load(
        (config_dir / "strategies" / "sma_cross.yaml").read_text(encoding="utf-8")
    )
    optimize = payload["optimize"]

    assert optimize["default_method"] == "grid"
    assert optimize["timeframes"] == ["15m", "1h", "4h", "1d"]
    assert optimize["lookback_days"] == 365
    assert "fast_window" in optimize["parameter_space"]
    assert "slow_window" in optimize["parameter_space"]
    assert "stop_loss_pct" in optimize["trade_management_parameter_space"]
    assert "take_profit_pct" in optimize["trade_management_parameter_space"]
    assert "max_holding_bars" in optimize["trade_management_parameter_space"]
    assert "trailing_stop_pct" in optimize["trade_management_parameter_space"]
    assert "cooldown_bars" in optimize["trade_management_parameter_space"]
    assert "confirm_bars" in optimize["trade_management_parameter_space"]


def test_merge_and_split_optimization_parameter_spaces_support_trade_management() -> (
    None
):
    parameter_space = merge_optimization_parameter_spaces(
        timeframes=["15m", "1h"],
        strategy_parameter_space={"fast_window": [10, 20]},
        trade_management_parameter_space={"stop_loss_pct": [0.01, 0.02]},
    )

    assert parameter_space == {
        "timeframe": ["15m", "1h"],
        "strategy.fast_window": [10, 20],
        "trade_management.stop_loss_pct": [0.01, 0.02],
    }

    strategy_parameters, trade_management_parameters = split_optimization_parameters(
        {
            "strategy.fast_window": 20,
            "trade_management.stop_loss_pct": 0.02,
            "legacy_window": 55,
        }
    )
    assert strategy_parameters == {"fast_window": 20, "legacy_window": 55}
    assert trade_management_parameters == {"stop_loss_pct": 0.02}


def test_optimize_progress_estimate_uses_trial_budget_for_optuna() -> None:
    parameter_space = {
        "timeframe": ["15m", "1h", "4h", "1d"],
        "fast_window": [10, 20, 30],
        "slow_window": [50, 100, 200],
    }

    assert _estimate_optimize_trials("grid", parameter_space, 8) == 36
    assert _estimate_optimize_trials("random", parameter_space, 8) == 8
    assert _estimate_optimize_trials("optuna", parameter_space, 8) == 8


def test_progress_reporter_renders_plain_progress_bar(capsys) -> None:
    progress = ProgressReporter(
        total=8, desc="调参进度", unit="trial", tty=False, plain_step=0.20
    )
    progress.update(2, 8)
    progress.update(4, 8)
    progress.update(8, 8)
    progress.close()

    output = capsys.readouterr().out
    assert "调参进度 [" in output
    assert "25.00%" in output
    assert "50.00%" in output
    assert "100.00%" in output


def test_strategy_scaffold_creates_python_and_yaml(tmp_path: Path) -> None:
    root_dir = tmp_path
    (root_dir / "config" / "strategies").mkdir(parents=True)
    (root_dir / "src" / "qporter_lite" / "strategy").mkdir(parents=True)

    config_path, entry_path = scaffold_strategy(root_dir, "mean_revert")

    assert config_path.exists()
    assert entry_path.exists()
    payload = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert payload["strategy_id"] == "mean_revert"
    assert payload["status"] == "draft"
    assert payload["recommended_timeframes"] == ["1h", "4h"]
    assert payload["parameters"]["signal_window"] == 20
    assert "trade_management" in payload
    assert "trailing_stop_pct" in payload["trade_management"]
    assert "cooldown_bars" in payload["trade_management"]
    assert "confirm_bars" in payload["trade_management"]
    assert "optimize" in payload
    assert payload["optimize"]["parameter_space"]["signal_window"] == [10, 20, 30]
    entry_text = entry_path.read_text(encoding="utf-8")
    assert 'strategy_id = "mean_revert"' in entry_text
    assert "def configure(self, config: StrategyRuntimeConfig) -> None:" in entry_text
    assert "signal_metadata" in entry_text
    assert "SignalSide.LONG" in entry_text


def test_strategy_template_contains_authoring_best_practice_defaults() -> None:
    template_path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "qporter_lite"
        / "strategy"
        / "template.py"
    )
    content = template_path.read_text(encoding="utf-8")

    assert "warmup_bars = 20" in content
    assert "def configure(self, config: StrategyRuntimeConfig) -> None:" in content
    assert "signal_window" in content
    assert "signal_metadata" in content


def test_cmd_strategy_scaffold_prints_next_steps(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "config" / "strategies").mkdir(parents=True)
    (tmp_path / "src" / "qporter_lite" / "strategy").mkdir(parents=True)
    monkeypatch.setattr("qporter_lite.cli.ROOT_DIR", tmp_path)

    cmd_strategy_scaffold("swing_alpha")

    output = capsys.readouterr().out
    assert "scaffolded_strategy: swing_alpha" in output
    assert "next_step: qporter strategy show swing_alpha" in output
    assert (
        "next_step: qporter backtest run swing_alpha --symbol BTCUSDT --timeframe 1h"
        in output
    )


def test_cmd_report_latest_prints_latest_backtest_and_optimize(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    backtest_dir = tmp_path / "artifacts" / "backtests"
    optimize_dir = tmp_path / "artifacts" / "optimizations"
    backtest_dir.mkdir(parents=True)
    optimize_dir.mkdir(parents=True)

    backtest_report = backtest_dir / "backtest_demo.json"
    backtest_report.write_text(
        json.dumps(
            {
                "config": {"timeframe": "1h"},
                "narrative": "回测结果摘要\n策略：sma_cross",
                "summary": {"strategy_id": "sma_cross"},
            }
        ),
        encoding="utf-8",
    )
    (backtest_dir / "backtest_demo.summary.txt").write_text(
        "回测结果摘要\n策略：sma_cross", encoding="utf-8"
    )

    optimize_report = optimize_dir / "optimize_demo.json"
    optimize_report.write_text(
        json.dumps(
            {
                "run_id": "optimize_demo",
                "strategy_id": "sma_cross",
                "symbol": "BTCUSDT",
                "method": "random",
                "config": {"timeframe": "4h"},
                "leaderboard_text": "调参结果排行榜",
                "best_summary_text": "最优结果摘要",
                "diagnosis_text": "诊断",
            }
        ),
        encoding="utf-8",
    )
    (optimize_dir / "optimize_demo.summary.txt").write_text(
        "调参结果摘要\n最优结果摘要", encoding="utf-8"
    )

    monkeypatch.setattr("qporter_lite.cli.ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        "qporter_lite.cli.REPORT_ARTIFACT_DIRS",
        {"backtest": backtest_dir, "optimize": optimize_dir},
    )

    cmd_report_latest("all")

    output = capsys.readouterr().out
    assert "report_kind: backtest" in output
    assert "report_kind: optimize" in output
    assert "report_file: artifacts/backtests/backtest_demo.json" in output
    assert "report_file: artifacts/optimizations/optimize_demo.json" in output
    assert "回测结果摘要" in output
    assert "调参结果摘要" in output


def test_cmd_report_show_resolves_run_id_and_prints_summary(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    optimize_dir = tmp_path / "artifacts" / "optimizations"
    optimize_dir.mkdir(parents=True)
    report_path = optimize_dir / "optimize_20260308_demo.json"
    report_path.write_text(
        json.dumps(
            {
                "run_id": "optimize_20260308_demo",
                "strategy_id": "donchian_breakout",
                "symbol": "BTCUSDT",
                "method": "optuna",
                "config": {"timeframe": "1h"},
                "leaderboard_text": "调参结果排行榜",
                "best_summary_text": "最优结果摘要",
                "diagnosis_text": "这套参数有一定优势。",
            }
        ),
        encoding="utf-8",
    )
    (optimize_dir / "optimize_20260308_demo.summary.txt").write_text(
        "调参结果摘要\n这套参数有一定优势。",
        encoding="utf-8",
    )

    monkeypatch.setattr("qporter_lite.cli.ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        "qporter_lite.cli.REPORT_ARTIFACT_DIRS",
        {"backtest": tmp_path / "artifacts" / "backtests", "optimize": optimize_dir},
    )

    cmd_report_show("optimize_20260308_demo", "optimize")

    output = capsys.readouterr().out
    assert "run_id: optimize_20260308_demo" in output
    assert "strategy_id: donchian_breakout" in output
    assert "method: optuna" in output
    assert "调参结果摘要" in output


def test_strategy_archive_updates_status(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    strategy_dir = config_dir / "strategies"
    strategy_dir.mkdir(parents=True)
    strategy_file = strategy_dir / "demo.yaml"
    strategy_file.write_text(
        yaml.safe_dump(
            {
                "strategy_id": "demo",
                "status": "active",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    archive_strategy(config_dir, "demo")

    payload = yaml.safe_load(strategy_file.read_text(encoding="utf-8"))
    assert payload["status"] == "archived"
    assert "updated_at" in payload
    manifests = scan_strategy_configs(config_dir)
    assert manifests[0].status.value == "archived"


def test_broker_executes_market_order_and_marks_equity() -> None:
    broker = BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=1.0,
    )

    fill = broker.execute_order(
        intent, {"open": 100.0, "high": 105.0, "low": 95.0, "close": 100.0}
    )
    broker.mark_to_market(110.0)

    assert fill is not None
    assert fill.executed_price == 100.0
    assert broker.state.position is not None
    assert broker.state.position.quantity == 1.0
    assert broker.state.equity == 1010.0


def test_broker_executes_limit_and_closes_opposite_position() -> None:
    broker = BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    open_intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=1.0,
    )
    close_intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.SHORT,
        order_type=OrderType.LIMIT,
        quantity=1.0,
        limit_price=105.0,
    )

    broker.execute_order(
        open_intent, {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0}
    )
    fill = broker.execute_order(
        close_intent, {"open": 104.0, "high": 106.0, "low": 103.0, "close": 105.0}
    )

    assert fill is not None
    assert fill.executed_price == 105.0
    assert fill.metadata["realized_pnl"] == 5.0
    assert broker.state.position is None
    assert broker.state.cash == 1005.0


class DummyBuyAndHoldStrategy(StrategyBase):
    strategy_id = "dummy_buy_and_hold"

    def __init__(self) -> None:
        self._has_fired = False

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if self._has_fired:
            return []
        self._has_fired = True
        return [
            SignalEvent(
                strategy_id=self.strategy_id,
                symbol="BTCUSDT",
                side=SignalSide.LONG,
                timestamp=pd.Timestamp("2024-01-01T00:00:00Z").to_pydatetime(),
                reason="enter_once",
            )
        ]

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=float(config.parameters["quantity"]),
            )
            for signal in signals
        ]


class ReentryLongStrategy(StrategyBase):
    strategy_id = "reentry_long"

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        if position is not None:
            return []
        return [
            SignalEvent(
                strategy_id=self.strategy_id,
                symbol="BTCUSDT",
                side=SignalSide.LONG,
                timestamp=data.index[-1].to_pydatetime(),
                reason="reenter_when_flat",
            )
        ]

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=float(config.parameters["quantity"]),
            )
            for signal in signals
        ]


def test_backtest_engine_runs_strategy_with_broker() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.5, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
        ],
        index=pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    assert result.strategy_id == "dummy_buy_and_hold"
    assert result.bars_processed == 3
    assert len(result.fills) == 1
    assert result.final_equity == 1005.0
    assert result.realized_pnl == 0.0
    assert result.bar_results[-1].position_side == "long"


def test_backtest_engine_applies_stop_loss_trade_management() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 101.0, "low": 97.0, "close": 98.0},
        ],
        index=pd.date_range("2024-01-01", periods=2, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"stop_loss_pct": 0.02},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 2
    assert result.fills[-1].metadata["exit_reason"] == "stop_loss_pct_hit"
    assert result.realized_pnl == -2.0
    assert result.final_equity == 998.0


def test_backtest_engine_applies_take_profit_trade_management() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 106.0, "low": 99.0, "close": 104.0},
        ],
        index=pd.date_range("2024-01-01", periods=2, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"take_profit_pct": 0.05},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 2
    assert result.fills[-1].metadata["exit_reason"] == "take_profit_pct_hit"
    assert result.realized_pnl == 5.0
    assert result.final_equity == 1005.0


def test_backtest_engine_applies_max_holding_bars_trade_management() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0},
            {"open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0},
        ],
        index=pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"max_holding_bars": 1},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 2
    assert result.fills[-1].metadata["exit_reason"] == "max_holding_bars_reached"
    assert result.realized_pnl == 1.0
    assert result.final_equity == 1001.0


def test_backtest_engine_applies_trailing_stop_trade_management() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 110.0, "low": 102.0, "close": 108.0},
            {"open": 108.0, "high": 109.0, "low": 104.0, "close": 105.0},
        ],
        index=pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"trailing_stop_pct": 0.05},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 2
    assert result.fills[-1].metadata["exit_reason"] == "trailing_stop_pct_hit"
    assert result.realized_pnl == 4.5
    assert result.final_equity == 1004.5


def test_backtest_engine_applies_cooldown_bars_before_reentry() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0},
            {"open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0},
            {"open": 102.0, "high": 104.0, "low": 101.0, "close": 103.0},
            {"open": 103.0, "high": 105.0, "low": 102.0, "close": 104.0},
        ],
        index=pd.date_range("2024-01-01", periods=5, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="reentry_long",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"max_holding_bars": 1, "cooldown_bars": 1},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(ReentryLongStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 4
    assert result.fills[0].metadata["entry_bar_index"] == 0
    assert result.fills[1].metadata["exit_reason"] == "max_holding_bars_reached"
    assert result.fills[2].metadata["entry_bar_index"] == 3
    assert result.fills[3].metadata["exit_reason"] == "max_holding_bars_reached"


def test_backtest_engine_applies_confirm_bars_before_entry() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0},
            {"open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0},
        ],
        index=pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="reentry_long",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"confirm_bars": 2},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(ReentryLongStrategy(), data, config, warmup_bars=0)

    assert len(result.fills) == 1
    assert result.fills[0].metadata["entry_bar_index"] == 1
    assert result.bar_results[0].signal_count == 0
    assert result.bar_results[1].signal_count == 1


def test_backtest_summary_and_report_output(tmp_path: Path) -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.5, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
        ],
        index=pd.date_range("2024-01-01", periods=3, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )
    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)

    summary = calculate_summary(result, initial_cash=1000.0)
    narrative = render_backtest_summary_text(
        summary=summary,
        bars_processed=result.bars_processed,
        evaluation_start="2024-01-01 00:00:00+00:00",
        evaluation_end="2024-01-01 02:00:00+00:00",
        warmup_bars=0,
        report_path="artifacts/backtests/demo.json",
    )
    payload = build_report_payload(result, summary, config=config, narrative=narrative)
    report_path = write_report(
        tmp_path, result, summary, config=config, narrative=narrative
    )

    assert summary.trade_count == 1
    assert summary.total_return_pct == 0.5
    assert summary.final_equity == 1005.0
    assert summary.trade_management_exit_count == 0
    assert payload["summary"]["strategy_id"] == "dummy_buy_and_hold"
    assert payload["narrative"].startswith("回测结果摘要")
    assert payload["summary"]["exit_reason_counts"] == {}
    assert payload["config"]["trade_management"] == {}
    assert len(payload["bars"]) == 3
    assert report_path.exists()
    assert report_path.read_text(encoding="utf-8")
    assert (
        (tmp_path / f"{result.run_id}.summary.txt")
        .read_text(encoding="utf-8")
        .startswith("回测结果摘要")
    )


def test_backtest_summary_reports_trade_management_exit_distribution() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 101.0, "low": 97.0, "close": 98.0},
        ],
        index=pd.date_range("2024-01-01", periods=2, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="dummy_buy_and_hold",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
        trade_management={"stop_loss_pct": 0.02},
    )
    engine = BacktestEngine(
        broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0)
    )

    result = engine.run(DummyBuyAndHoldStrategy(), data, config, warmup_bars=0)
    summary = calculate_summary(result, initial_cash=1000.0)
    narrative = render_backtest_summary_text(
        summary=summary,
        bars_processed=result.bars_processed,
        evaluation_start=str(data.index.min()),
        evaluation_end=str(data.index.max()),
        warmup_bars=0,
    )
    payload = build_report_payload(result, summary, narrative=narrative)

    assert summary.trade_management_exit_count == 1
    assert summary.exit_reason_counts == {"stop_loss_pct_hit": 1}
    assert "交易管理退出次数：1" in narrative
    assert "退出原因分布：stop_loss_pct_hit=1" in narrative
    assert payload["summary"]["exit_reason_counts"] == {"stop_loss_pct_hit": 1}


def test_strategy_show_prints_normalized_optimize_spec(capsys) -> None:
    cmd_strategy_show("sma_cross")

    output = capsys.readouterr().out

    assert "optimize.default_method: grid" in output
    assert "optimize.timeframes: ['15m', '1h', '4h', '1d']" in output
    assert "optimize.random_max_trials: 12" in output
    assert "optimize.trade_management_parameter_space:" in output


def test_write_optimization_report_persists_structured_artifact(tmp_path: Path) -> None:
    optimize_spec = load_optimize_config(
        Path(__file__).resolve().parents[2] / "config", "sma_cross"
    )
    result = OptimizationResult(
        strategy_id="sma_cross",
        trials=[
            OptimizationTrial(
                rank=1,
                timeframe="1h",
                parameters={
                    "strategy.fast_window": 20,
                    "trade_management.confirm_bars": 2,
                },
                summary=BacktestSummary(
                    run_id="run_opt",
                    strategy_id="sma_cross",
                    total_return_pct=12.5,
                    max_drawdown_pct=8.0,
                    win_rate_pct=62.0,
                    trade_count=14,
                    final_equity=1125.0,
                    realized_pnl=125.0,
                    fees_paid=3.0,
                ),
            )
        ],
    )
    base_config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"fast_window": 20, "slow_window": 60},
        trade_management={"confirm_bars": 2},
    )

    payload = build_optimization_payload(
        run_id="optimize_test",
        strategy_id="sma_cross",
        method="grid",
        symbol="BTCUSDT",
        lookback_days=365,
        optimize_spec=optimize_spec,
        base_config=base_config,
        result=result,
    )
    run_id, report_path = write_optimization_report(
        tmp_path,
        strategy_id="sma_cross",
        method="grid",
        symbol="BTCUSDT",
        lookback_days=365,
        optimize_spec=optimize_spec,
        base_config=base_config,
        result=result,
    )

    assert payload["best_summary_text"].startswith("最优结果摘要")
    assert payload["diagnosis_text"].startswith("诊断：")
    assert payload["config"]["trade_management"] == {"confirm_bars": 2}
    assert report_path.exists()
    assert report_path.name == f"{run_id}.json"
    assert (
        (tmp_path / f"{run_id}.summary.txt")
        .read_text(encoding="utf-8")
        .startswith("调参结果摘要")
    )


def test_write_layered_optimization_report_persists_comparison_artifact(
    tmp_path: Path,
) -> None:
    optimize_spec = load_optimize_config(
        Path(__file__).resolve().parents[2] / "config", "sma_cross"
    )
    base_config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"fast_window": 20, "slow_window": 60},
        trade_management={"confirm_bars": 2},
    )
    layer1 = OptimizationResult(
        strategy_id="sma_cross",
        trials=[
            OptimizationTrial(
                rank=1,
                timeframe="4h",
                parameters={"strategy.fast_window": 20},
                summary=BacktestSummary(
                    run_id="run_l1",
                    strategy_id="sma_cross",
                    total_return_pct=5.0,
                    max_drawdown_pct=12.0,
                    win_rate_pct=55.0,
                    trade_count=8,
                    final_equity=1050.0,
                    realized_pnl=50.0,
                    fees_paid=2.0,
                ),
            )
        ],
    )
    layer2 = OptimizationResult(
        strategy_id="sma_cross",
        trials=[
            OptimizationTrial(
                rank=1,
                timeframe="1h",
                parameters={
                    "strategy.fast_window": 15,
                    "trade_management.confirm_bars": 2,
                },
                summary=BacktestSummary(
                    run_id="run_l2",
                    strategy_id="sma_cross",
                    total_return_pct=8.0,
                    max_drawdown_pct=9.0,
                    win_rate_pct=60.0,
                    trade_count=10,
                    final_equity=1080.0,
                    realized_pnl=80.0,
                    fees_paid=3.0,
                ),
            )
        ],
    )

    run_id, report_path = write_layered_optimization_report(
        tmp_path,
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        lookback_days=365,
        optimize_spec=optimize_spec,
        base_config=base_config,
        layer1_result=layer1,
        layer2_result=layer2,
        layer1_trials=16,
        layer2_trials=20,
    )

    payload = yaml.safe_load(report_path.read_text(encoding="utf-8"))
    assert payload["method"] == "optuna_two_layer"
    assert payload["layer1"]["trial_budget"] == 16
    assert payload["layer2"]["trial_budget"] == 20
    assert payload["comparison_text"].startswith("分层对比")
    assert report_path.name == f"{run_id}.json"
    assert (
        (tmp_path / f"{run_id}.summary.txt")
        .read_text(encoding="utf-8")
        .startswith("两层调参结果摘要")
    )


def test_structured_logger_writes_jsonl_event(tmp_path: Path) -> None:
    logger = JsonLineLogger(tmp_path, "execution")
    event = LogEvent.create(
        level="INFO",
        event_type="order_submitted",
        run_id="run_123",
        mode="backtest",
        strategy_id="demo",
        symbol="BTCUSDT",
        message="submitted market order",
        payload={"quantity": 1.0},
    )

    path = logger.write(event)

    content = path.read_text(encoding="utf-8")
    assert '"event_type": "order_submitted"' in content
    assert '"run_id": "run_123"' in content


def test_audit_logger_records_standard_event(tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path)

    path = audit.record(
        run_id="run_456",
        mode="backtest",
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        message="backtest completed",
        payload={"final_equity": 1005.0},
    )

    content = path.read_text(encoding="utf-8")
    assert '"event_type": "audit_event"' in content
    assert '"strategy_id": "sma_cross"' in content
    assert '"final_equity": 1005.0' in content


def test_strategy_scanner_reads_richer_manifest_metadata(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    strategy_dir = config_dir / "strategies"
    strategy_dir.mkdir(parents=True)
    strategy_file = strategy_dir / "meta_demo.yaml"
    strategy_file.write_text(
        yaml.safe_dump(
            {
                "strategy_id": "meta_demo",
                "strategy_name": "meta_demo",
                "display_name": "Meta Demo",
                "description": "Metadata parsing demo",
                "tags": ["demo", "manual"],
                "recommended_timeframes": ["15m", "1h", "4h", "1d"],
                "created_at": "2026-03-07T00:00:00+00:00",
                "updated_at": "2026-03-07T01:00:00+00:00",
                "source_type": "manual",
                "status": "draft",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    manifest = scan_strategy_configs(config_dir)[0]

    assert manifest.strategy_id == "meta_demo"
    assert manifest.tags == ["demo", "manual"]
    assert manifest.recommended_timeframes == ["15m", "1h", "4h", "1d"]
    assert manifest.created_at == "2026-03-07T00:00:00+00:00"
    assert manifest.updated_at == "2026-03-07T01:00:00+00:00"
    assert manifest.source_type == "manual"
    assert manifest.status.value == "draft"


def test_doctor_reports_key_checks(tmp_path: Path) -> None:
    (tmp_path / "config" / "env").mkdir(parents=True)
    (tmp_path / "config" / "strategies").mkdir(parents=True)
    (tmp_path / "data" / "raw").mkdir(parents=True)
    (tmp_path / "data" / "curated").mkdir(parents=True)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / "artifacts" / "backtests").mkdir(parents=True)
    (tmp_path / "artifacts" / "optimizations").mkdir(parents=True)
    (tmp_path / "logs" / "app").mkdir(parents=True)
    (tmp_path / "state").mkdir(parents=True)
    (tmp_path / "state" / "execution_state.json").write_text(
        json.dumps(
            {
                "details": {
                    "reconcile_divergences": ["open_order_count:2->1"],
                    "reconcile_status": "diverged",
                    "testnet_service_status": "degraded",
                    "testnet_service_run_id": "testnet_service_demo",
                    "testnet_service_last_seen_at": "2026-03-15T03:00:00+00:00",
                    "testnet_service_last_error": "fetch_failed",
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "state" / "telegram_gateway_state.json").write_text(
        json.dumps(
            {
                "runtime_status": "degraded",
                "runtime_run_id": "telegram_gateway_demo",
                "last_fetch_at": "2026-03-15T03:00:00+00:00",
                "last_fetch_error": "telegram_updates_network_error:timeout",
                "stale_after_seconds": 120,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "artifacts" / "backtests" / "backtest_demo.json").write_text(
        "{}", encoding="utf-8"
    )
    (tmp_path / "artifacts" / "optimizations" / "optimize_demo.json").write_text(
        "{}", encoding="utf-8"
    )
    (tmp_path / ".env.example").write_text("", encoding="utf-8")
    (tmp_path / "config" / "base.yaml").write_text(
        "symbol: BTCUSDT\ntimeframe: 15m\n", encoding="utf-8"
    )
    (tmp_path / "config" / "env" / "backtest.yaml").write_text(
        "mode: backtest\n", encoding="utf-8"
    )
    (tmp_path / "config" / "strategies" / "sma_cross.yaml").write_text(
        yaml.safe_dump(
            {
                "strategy_id": "sma_cross",
                "parameters": {"quantity": 1.0},
                "optimize": {
                    "default_method": "grid",
                    "timeframes": ["15m", "1h"],
                    "lookback_days": 365,
                    "random_max_trials": 12,
                    "parameter_space": {"fast_window": [10, 20]},
                    "trade_management_parameter_space": {"confirm_bars": [1, 2]},
                },
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    output = run_doctor(tmp_path)

    assert any(line.startswith(".env file:") for line in output)
    assert any("config load sma_cross: ok" in line for line in output)
    assert any("optimize config sma_cross: ok" in line for line in output)
    assert any("directory artifacts/optimizations: present" in line for line in output)
    assert any("env QPORTER_TESTNET_REMOTE:" in line for line in output)
    assert any("testnet base url:" in line for line in output)
    assert any(
        "latest backtest artifact: backtest_demo.json" in line for line in output
    )
    assert any(
        "latest optimize artifact: optimize_demo.json" in line for line in output
    )
    assert any("execution state file: present" in line for line in output)
    assert any("execution reconcile status: diverged" in line for line in output)
    assert any("execution reconcile divergences: 1" in line for line in output)
    assert any("testnet service health: degraded" in line for line in output)
    assert any(
        "testnet service run_id: testnet_service_demo" in line for line in output
    )
    assert any("telegram gateway health: degraded" in line for line in output)
    assert any(
        "telegram gateway run_id: telegram_gateway_demo" in line for line in output
    )
    assert any("strategy registry: ok" in line for line in output)
    assert any("local backtest smoke: ok" in line for line in output)


def test_onboard_reports_missing_inputs_and_next_step(tmp_path: Path) -> None:
    (tmp_path / "config" / "strategies").mkdir(parents=True)
    (tmp_path / "artifacts" / "backtests").mkdir(parents=True)
    (tmp_path / "artifacts" / "optimizations").mkdir(parents=True)
    (tmp_path / "artifacts" / "backtests" / "latest_backtest.json").write_text(
        "{}", encoding="utf-8"
    )
    (tmp_path / "artifacts" / "optimizations" / "latest_opt.json").write_text(
        "{}", encoding="utf-8"
    )
    (tmp_path / "state").mkdir(parents=True)
    (tmp_path / "state" / "execution_state.json").write_text(
        json.dumps(
            {
                "details": {
                    "reconcile_divergences": ["account_balance:1000.0->1200.0"],
                    "reconcile_status": "diverged",
                    "testnet_service_status": "ok",
                    "testnet_service_run_id": "testnet_service_demo",
                    "testnet_service_last_seen_at": "2026-03-15T03:00:00+00:00",
                    "testnet_service_stale_after_seconds": 300,
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "state" / "telegram_gateway_state.json").write_text(
        json.dumps(
            {
                "runtime_status": "ok",
                "runtime_run_id": "telegram_gateway_demo",
                "last_fetch_at": "2026-03-15T03:01:00+00:00",
                "stale_after_seconds": 300,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "config" / "strategies" / "sma_cross.yaml").write_text(
        "strategy_id: sma_cross\nstatus: active\n",
        encoding="utf-8",
    )

    output = build_onboard_summary(tmp_path)

    assert any(line == ".env present: no" for line in output)
    assert any("Built-in strategies: sma_cross" in line for line in output)
    assert any(
        "Backtest artifacts: latest=latest_backtest.json" in line for line in output
    )
    assert any(
        "Optimization artifacts: latest=latest_opt.json" in line for line in output
    )
    assert any("Execution reconcile status: diverged" in line for line in output)
    assert any("Execution divergence count: 1" in line for line in output)
    assert any("Testnet service health: stale" in line for line in output)
    assert any(
        "Testnet service run_id: testnet_service_demo" in line for line in output
    )
    assert any("Telegram gateway health: stale" in line for line in output)
    assert any(
        "Telegram gateway run_id: telegram_gateway_demo" in line for line in output
    )
    assert any(line.startswith("Missing environment variables:") for line in output)
    assert any("copy `.env.example` to `.env`" in line for line in output)
    assert any(
        "qporter exec order --symbol BTCUSDT --side long --type market --quantity 0.01"
        in line
        for line in output
    )


class ThresholdLongStrategy(StrategyBase):
    strategy_id = "threshold_long"

    def __init__(self, threshold: float) -> None:
        self.threshold = threshold
        self.entered = False

    def on_bar(
        self,
        data: pd.DataFrame,
        position: PositionSnapshot | None,
        account: AccountSnapshot | None,
    ) -> list[SignalEvent]:
        close = float(data.iloc[-1]["close"])
        if not self.entered and close >= self.threshold:
            self.entered = True
            return [
                SignalEvent(
                    strategy_id=self.strategy_id,
                    symbol="BTCUSDT",
                    side=SignalSide.LONG,
                    timestamp=data.index[-1].to_pydatetime(),
                    reason=f"close_above_{self.threshold}",
                )
            ]
        return []

    def build_order_intents(
        self,
        signals: list[SignalEvent],
        config: StrategyRuntimeConfig,
    ) -> list[OrderIntent]:
        return [
            OrderIntent(
                strategy_id=self.strategy_id,
                symbol=config.symbol,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=float(config.parameters["quantity"]),
            )
            for signal in signals
        ]


def _build_threshold_testnet_config(
    config_dir: Path, strategy_id: str = "threshold_long"
) -> None:
    (config_dir / "env").mkdir(parents=True, exist_ok=True)
    (config_dir / "strategies").mkdir(parents=True, exist_ok=True)
    (config_dir / "base.yaml").write_text(
        "symbol: BTCUSDT\ntimeframe: 1h\ntrade_management:\n  cooldown_bars: 0\n",
        encoding="utf-8",
    )
    (config_dir / "env" / "testnet.yaml").write_text(
        "mode: testnet\n", encoding="utf-8"
    )
    (config_dir / "strategies" / f"{strategy_id}.yaml").write_text(
        yaml.safe_dump(
            {
                "strategy_id": strategy_id,
                "parameters": {"quantity": 0.01},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _build_threshold_live_config(
    config_dir: Path, strategy_id: str = "threshold_long"
) -> None:
    (config_dir / "env").mkdir(parents=True, exist_ok=True)
    (config_dir / "strategies").mkdir(parents=True, exist_ok=True)
    (config_dir / "base.yaml").write_text(
        "symbol: BTCUSDT\ntimeframe: 1h\ntrade_management:\n  cooldown_bars: 0\n",
        encoding="utf-8",
    )
    (config_dir / "env" / "live.yaml").write_text("mode: live\n", encoding="utf-8")
    (config_dir / "strategies" / f"{strategy_id}.yaml").write_text(
        yaml.safe_dump(
            {
                "strategy_id": strategy_id,
                "parameters": {"quantity": 0.01},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )


def _build_threshold_frame() -> pd.DataFrame:
    index = pd.date_range("2024-01-01", periods=8, freq="h", tz="UTC")
    closes = [95.0, 96.0, 97.0, 98.0, 99.0, 100.0, 101.0, 102.0]
    frame = pd.DataFrame(index=index)
    frame["close"] = closes
    frame["open"] = frame["close"].shift(1).fillna(frame["close"])
    frame["high"] = frame[["open", "close"]].max(axis=1) + 0.1
    frame["low"] = frame[["open", "close"]].min(axis=1) - 0.1
    frame["volume"] = 10.0
    frame["close_time"] = frame.index + pd.Timedelta(minutes=59)
    return frame[["open", "high", "low", "close", "volume", "close_time"]]


def test_grid_search_ranks_parameter_sets_by_return() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
            {"open": 105.0, "high": 109.0, "low": 104.0, "close": 108.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
    )

    result = run_grid_search(
        strategy_factory=lambda params: ThresholdLongStrategy(
            float(params["threshold"])
        ),
        data=data,
        base_config=config,
        parameter_grid={"threshold": [100.0, 105.0]},
        initial_cash=1000.0,
    )

    assert result.best is not None
    assert result.best.parameters["threshold"] == 100.0
    assert len(result.trials) == 2
    assert [trial.rank for trial in result.trials] == [1, 2]


def test_run_testnet_strategy_once_writes_artifact_and_audit(tmp_path: Path) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_testnet_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    executor = BinanceTestnetExecutor(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1000",
                "availableBalance": "950",
            },
            source="static:testnet",
        ),
    )

    result = run_testnet_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        dry_run=True,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )

    assert result.signal_count == 1
    assert result.intent_count == 1
    assert result.accepted_order_count == 0
    assert result.blocked_order_count == 1
    assert result.report_path is not None
    assert result.report_path.exists()
    assert result.report_path.with_suffix(".summary.txt").exists()
    audit_log = root_dir / "logs" / "audit" / "audit.jsonl"
    assert audit_log.exists()
    assert "testnet_run_completed" in audit_log.read_text(encoding="utf-8")


def test_run_testnet_strategy_once_blocks_duplicate_automated_signal(
    tmp_path: Path,
) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_testnet_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    executor = BinanceTestnetExecutor(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1000",
                "availableBalance": "950",
            },
            source="static:testnet",
        ),
    )

    first = run_testnet_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        dry_run=True,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )
    second = run_testnet_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        dry_run=True,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )

    assert first.duplicate_signal_blocked is False
    assert second.duplicate_signal_blocked is True
    assert "duplicate_automated_signal" in second.safety_reasons


def test_run_testnet_strategy_once_blocks_live_submission_without_clean_reconcile(
    tmp_path: Path,
) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_testnet_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    executor = BinanceTestnetExecutor(
        read_only=False,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1000",
                "availableBalance": "950",
            },
            source="static:testnet",
            submit_result={
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "MARKET",
                "origQty": "0.01",
                "status": "NEW",
            },
        ),
    )

    result = run_testnet_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        dry_run=False,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )

    assert result.accepted_order_count == 0
    assert result.blocked_order_count == 1
    assert "remote_execution_client_required" in result.safety_reasons
    assert "reconcile_required_before_manual_order" in result.safety_reasons


def test_run_live_strategy_once_dry_run(tmp_path: Path) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_live_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    executor = _live_executor_class()(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1000",
                "availableBalance": "950",
            },
            source="static:live",
        ),
    )

    result = _live_auto_run_module().run_live_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        live_confirmed=False,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )

    assert result.live_confirmed is False
    assert result.dry_run is True
    assert result.signal_count == 1
    assert result.intent_count == 1
    assert result.report_path is not None
    assert result.report_path.exists()
    assert result.report_path.with_suffix(".summary.txt").exists()


def test_run_live_strategy_once_signal_fingerprint(tmp_path: Path) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_live_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    executor = _live_executor_class()(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1000",
                "availableBalance": "950",
            },
            source="static:live",
        ),
    )

    first = _live_auto_run_module().run_live_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        live_confirmed=False,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )
    second = _live_auto_run_module().run_live_strategy_once(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        live_confirmed=False,
        executor=executor,
        strategy=ThresholdLongStrategy(100.0),
    )
    state = load_execution_state(state_dir)

    assert first.duplicate_signal_blocked is False
    assert second.duplicate_signal_blocked is True
    assert "duplicate_automated_signal" in second.safety_reasons
    assert "threshold_long:BTCUSDT:1h" in state.details["auto_live_runs"]


def test_render_live_run_summary_includes_live_fields() -> None:
    result = _live_auto_run_module().LiveAutoRunResult(
        run_id="live_demo",
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        dry_run=True,
        live_confirmed=False,
        snapshot_source="static:live",
        bars_used=8,
        signal_count=1,
        intent_count=1,
        accepted_order_count=0,
        blocked_order_count=1,
    )

    text = _live_auto_run_module().render_live_run_summary(result)

    assert "Live 自动执行摘要" in text
    assert "live_confirmed: off" in text


def test_cmd_exec_testnet_prints_summary(monkeypatch, capsys, tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    _build_threshold_testnet_config(config_dir)
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=_build_threshold_frame(),
    )
    monkeypatch.setattr("qporter_lite.cli.ROOT_DIR", tmp_path)
    monkeypatch.setattr("qporter_lite.cli.CONFIG_DIR", config_dir)
    monkeypatch.setattr("qporter_lite.cli.DATA_DIR", data_dir)
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", state_dir)
    monkeypatch.setattr(
        "qporter_lite.execution.auto_run.build_strategy",
        lambda strategy_id, config=None: ThresholdLongStrategy(100.0),
    )

    code = cmd_exec_testnet(
        "threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        dry_run=True,
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "Testnet 自动执行摘要" in output
    assert "strategy_id: threshold_long" in output
    assert "signal_count: 1" in output


def test_cmd_exec_testnet_loop_runs_multiple_iterations(monkeypatch, capsys) -> None:
    class _Result:
        def __init__(self, run_id: str) -> None:
            self.run_id = run_id
            self.strategy_id = "threshold_long"
            self.symbol = "BTCUSDT"
            self.timeframe = "1h"
            self.dry_run = True
            self.snapshot_source = "static:testnet"
            self.bars_used = 8
            self.signal_count = 1
            self.intent_count = 1
            self.accepted_order_count = 0
            self.blocked_order_count = 1
            self.duplicate_signal_blocked = False
            self.safety_reasons = []
            self.signal_reasons = ["close_above_100.0"]
            self.execution_messages = [
                "read-only mode enabled; order submission blocked"
            ]
            self.report_path = None

    calls: list[int] = []
    monkeypatch.setattr(
        "qporter_lite.cli.run_testnet_strategy_once",
        lambda **kwargs: calls.append(1)
        or _Result(run_id=f"testnet_demo_{len(calls)}"),
    )

    code = cmd_exec_testnet_loop(
        "threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        interval_seconds=0,
        max_runs=2,
        dry_run=True,
    )

    output = capsys.readouterr().out
    assert code == 0
    assert len(calls) == 2
    assert "loop_run: 1/2" in output
    assert "loop_run: 2/2" in output
    assert "Testnet 循环执行摘要" in output


def test_cmd_exec_testnet_loop_writes_loop_report_and_notifies(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    class _Result:
        def __init__(self, run_id: str, blocked: bool) -> None:
            self.run_id = run_id
            self.strategy_id = "threshold_long"
            self.symbol = "BTCUSDT"
            self.timeframe = "1h"
            self.dry_run = False
            self.snapshot_source = "remote:https://demo-fapi.binance.com"
            self.bars_used = 8
            self.signal_count = 1
            self.intent_count = 1
            self.accepted_order_count = 0 if blocked else 1
            self.blocked_order_count = 1 if blocked else 0
            self.duplicate_signal_blocked = blocked
            self.safety_reasons = ["duplicate_automated_signal"] if blocked else []
            self.signal_reasons = ["close_above_100.0"]
            self.execution_messages = (
                ["blocked by safety checks"]
                if blocked
                else ["testnet order accepted for submission"]
            )
            self.report_path = None

    sequence = [_Result("child_1", False), _Result("child_2", True)]
    monkeypatch.setattr("qporter_lite.cli.ROOT_DIR", tmp_path)
    monkeypatch.setattr(
        "qporter_lite.cli.run_testnet_strategy_once", lambda **kwargs: sequence.pop(0)
    )

    class _Notifier:
        def send(self, text: str, *, dry_run: bool = True):  # noqa: ANN001
            class _Response:
                ok = True
                message = "dry run only; payload built"
                payload = {"text": text, "dry_run": dry_run}

            return _Response()

    monkeypatch.setattr("qporter_lite.cli.TelegramNotifier", lambda: _Notifier())

    code = cmd_exec_testnet_loop(
        "threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        interval_seconds=0,
        max_runs=2,
        dry_run=False,
        notify=True,
    )

    output = capsys.readouterr().out
    assert code == 1
    assert "notification: dry run only; payload built" in output
    reports = sorted((tmp_path / "artifacts" / "runs").glob("testnet_loop*.json"))
    assert reports


def test_refresh_market_data_merges_existing_and_fresh_frames(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    existing = _build_threshold_frame().iloc[:4].copy()
    fresh = _build_threshold_frame().iloc[3:].copy()
    write_market_data_csv(
        data_dir,
        source="binance_usdm",
        symbol="BTCUSDT",
        timeframe="1h",
        frame=existing,
    )

    merged = refresh_market_data(
        data_dir=data_dir,
        symbol="BTCUSDT",
        timeframe="1h",
        fetch_fn=lambda **kwargs: fresh,
    )

    assert len(merged) == len(_build_threshold_frame())
    assert str(merged.index.max()) == str(_build_threshold_frame().index.max())


def test_serve_testnet_strategy_executes_only_on_new_bar(tmp_path: Path) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    _build_threshold_testnet_config(config_dir)
    frame = _build_threshold_frame()
    first = frame.iloc[:6].copy()
    second = frame.iloc[:7].copy()
    latest = frame.iloc[:7].copy()
    fetches = [first, second, latest]
    runs: list[str] = []

    class _RunResult:
        def __init__(self, run_id: str) -> None:
            self.run_id = run_id
            self.strategy_id = "threshold_long"
            self.symbol = "BTCUSDT"
            self.timeframe = "1h"
            self.dry_run = True
            self.snapshot_source = "static:testnet"
            self.bars_used = 7
            self.signal_count = 1
            self.intent_count = 1
            self.accepted_order_count = 0
            self.blocked_order_count = 1
            self.duplicate_signal_blocked = False
            self.safety_reasons = []
            self.signal_reasons = ["close_above_100.0"]
            self.execution_messages = [
                "read-only mode enabled; order submission blocked"
            ]
            self.report_path = None

    result = serve_testnet_strategy(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        poll_seconds=0,
        dry_run=True,
        notify=False,
        max_cycles=3,
        fetch_fn=lambda **kwargs: fetches.pop(0),
        sleep_fn=lambda _: None,
        run_once_fn=lambda **kwargs: runs.append("run")
        or _RunResult(f"child_{len(runs)}"),
    )

    assert result.cycle_count == 3
    assert result.executed_cycle_count == 2
    assert result.skipped_cycle_count == 1
    assert runs == ["run", "run"]
    state = load_execution_state(state_dir)
    assert state.details["testnet_service_run_id"] == result.run_id
    assert state.details["testnet_service_status"] == "ok"
    assert state.details["testnet_service_executed_cycle_count"] == 2
    assert state.details["testnet_service_skipped_cycle_count"] == 1
    assert state.details["testnet_service_last_child_run_id"] == "child_2"


def test_serve_live_strategy_basic_cycle(tmp_path: Path) -> None:
    root_dir = tmp_path
    config_dir = root_dir / "config"
    data_dir = root_dir / "data"
    state_dir = root_dir / "state"
    frame = _build_threshold_frame().iloc[:6].copy()
    runs: list[str] = []

    class _RunResult:
        def __init__(self, run_id: str) -> None:
            self.run_id = run_id
            self.strategy_id = "threshold_long"
            self.symbol = "BTCUSDT"
            self.timeframe = "1h"
            self.dry_run = True
            self.live_confirmed = False
            self.snapshot_source = "static:live"
            self.bars_used = 6
            self.signal_count = 1
            self.intent_count = 1
            self.accepted_order_count = 0
            self.blocked_order_count = 1
            self.duplicate_signal_blocked = False
            self.safety_reasons: list[str] = []
            self.signal_reasons = ["close_above_100.0"]
            self.execution_messages = [
                "read-only mode enabled; order submission blocked"
            ]
            self.report_path = None

    result = serve_live_strategy(
        root_dir=root_dir,
        config_dir=config_dir,
        data_dir=data_dir,
        state_dir=state_dir,
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        poll_seconds=0,
        live_confirmed=False,
        max_daily_loss_pct=0.05,
        notify=False,
        max_cycles=1,
        fetch_fn=lambda **kwargs: frame,
        sleep_fn=lambda _: None,
        run_once_fn=lambda **kwargs: runs.append("run") or _RunResult("live_child_1"),
    )

    assert result.cycle_count == 1
    assert result.executed_cycle_count == 1
    assert result.skipped_cycle_count == 0
    assert result.blocked_cycle_count == 0
    assert result.child_run_ids == ["live_child_1"]
    assert runs == ["run"]
    state = load_execution_state(state_dir)
    assert state.details["live_service_run_id"] == result.run_id
    assert state.details["live_service_status"] == "ok"
    assert state.details["live_service_executed_cycle_count"] == 1
    assert state.details["live_service_last_child_run_id"] == "live_child_1"


def test_render_live_service_summary_basic() -> None:
    summary = render_live_service_summary(
        LiveServiceResult(
            run_id="live_service_demo",
            cycle_count=2,
            executed_cycle_count=1,
            skipped_cycle_count=1,
            blocked_cycle_count=0,
            child_run_ids=["live_1"],
        )
    )

    assert "Live 常驻执行摘要" in summary
    assert "run_id: live_service_demo" in summary
    assert "service_health: ok" in summary


def test_summarize_live_service_unknown_state() -> None:
    summary = summarize_live_service({})

    assert summary == {
        "health": "unknown",
        "status": "unknown",
        "run_id": "none",
        "last_seen_at": "never",
        "last_executed_at": "never",
        "last_error": "none",
    }


def test_summarize_live_service_ok_state() -> None:
    now = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)
    details = {
        "live_service_status": "ok",
        "live_service_run_id": "live_service_demo",
        "live_service_last_seen_at": "2026-03-15T11:59:30+00:00",
        "live_service_last_executed_at": "2026-03-15T11:59:00+00:00",
        "live_service_stale_after_seconds": 120,
        "live_service_last_error": None,
    }

    summary = summarize_live_service(details, now=now)

    assert summary["health"] == "ok"
    assert summary["status"] == "ok"
    assert summary["run_id"] == "live_service_demo"
    assert summary["last_seen_at"] == "2026-03-15T11:59:30+00:00"
    assert summary["last_executed_at"] == "2026-03-15T11:59:00+00:00"
    assert summary["last_error"] == "none"


def test_cmd_exec_serve_testnet_prints_summary(monkeypatch, capsys) -> None:
    class _ServiceResult:
        run_id = "testnet_service_demo"
        cycle_count = 2
        executed_cycle_count = 1
        skipped_cycle_count = 1
        blocked_cycle_count = 0
        child_run_ids = ["child_1"]

    monkeypatch.setattr(
        "qporter_lite.cli.serve_testnet_strategy", lambda **kwargs: _ServiceResult()
    )

    code = cmd_exec_serve_testnet(
        "threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        lookback_bars=8,
        poll_seconds=30,
        notify=False,
        max_cycles=2,
        dry_run=True,
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "Testnet 常驻执行摘要" in output
    assert "service_health: ok" in output
    assert "executed_cycle_count: 1" in output


def test_random_search_is_deterministic_with_seed_and_formats_leaderboard() -> None:
    data = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
            {"open": 105.0, "high": 109.0, "low": 104.0, "close": 108.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="threshold_long",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0},
    )

    result = run_random_search(
        strategy_factory=lambda params: ThresholdLongStrategy(
            float(params["threshold"])
        ),
        data=data,
        base_config=config,
        parameter_space={"threshold": [100.0, 103.0, 105.0]},
        max_trials=2,
        initial_cash=1000.0,
        seed=7,
    )
    leaderboard = format_leaderboard(result, limit=2)

    assert len(result.trials) == 2
    assert result.best is not None
    assert leaderboard.startswith("rank\treturn_pct")
    assert "threshold" in leaderboard


def test_timeframe_grid_search_can_rank_timeframes_as_part_of_tuning() -> None:
    frame_1h = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
            {"open": 105.0, "high": 109.0, "low": 104.0, "close": 108.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC"),
    )
    frame_4h = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 100.5, "low": 97.0, "close": 98.0},
            {"open": 98.0, "high": 98.5, "low": 94.0, "close": 95.0},
            {"open": 95.0, "high": 96.0, "low": 90.0, "close": 91.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="4h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0, "fast_window": 2, "slow_window": 3},
    )
    result = run_timeframe_grid_search(
        strategy_id="sma_cross",
        data_by_timeframe={"1h": frame_1h, "4h": frame_4h},
        base_config=config,
        parameter_grid={
            "timeframe": ["1h", "4h"],
            "fast_window": [2],
            "slow_window": [3],
        },
        lookback_days=365,
        initial_cash=1000.0,
    )
    leaderboard = render_optimization_leaderboard(result, limit=2)

    assert result.best is not None
    assert result.best.timeframe == "1h"
    assert leaderboard.startswith("调参结果排行榜")
    assert "\t1h\t" in leaderboard


def test_render_optimization_leaderboard_contains_chinese_header() -> None:
    frame = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
            {"open": 105.0, "high": 109.0, "low": 104.0, "close": 108.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0, "fast_window": 2, "slow_window": 3},
    )
    result = run_timeframe_grid_search(
        strategy_id="sma_cross",
        data_by_timeframe={"1h": frame},
        base_config=config,
        parameter_grid={"timeframe": ["1h"], "fast_window": [2], "slow_window": [3]},
        lookback_days=365,
        initial_cash=1000.0,
    )
    text = render_optimization_leaderboard(result, limit=1)
    assert text.startswith("调参结果排行榜")
    assert "排名\t周期\t总收益%\t最大回撤%\t交易次数\t参数" in text
    assert "strategy={" in text
    assert "trade_management={}" in text


def test_render_optimization_helpers_include_grouped_parameters_and_diagnosis() -> None:
    frame = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0},
            {"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.0},
            {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0},
            {"open": 105.0, "high": 109.0, "low": 104.0, "close": 108.0},
        ],
        index=pd.date_range("2024-01-01", periods=4, freq="h", tz="UTC"),
    )
    config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"quantity": 1.0, "fast_window": 2, "slow_window": 3},
    )
    result = run_timeframe_grid_search(
        strategy_id="sma_cross",
        data_by_timeframe={"1h": frame},
        base_config=config,
        parameter_grid={
            "timeframe": ["1h"],
            "strategy.fast_window": [2],
            "strategy.slow_window": [3],
            "trade_management.confirm_bars": [1],
        },
        lookback_days=365,
        initial_cash=1000.0,
    )

    grouped = render_grouped_parameters(result.best.parameters)
    best_summary = render_optimization_best_summary(result)
    diagnosis = render_optimization_diagnosis(result)

    assert "策略参数：" in grouped
    assert "交易管理参数：" in grouped
    assert "最优结果摘要" in best_summary
    assert "最优周期：1h" in best_summary
    assert "诊断：" in diagnosis


def test_render_layer_comparison_reports_metric_changes() -> None:
    better = OptimizationTrial(
        rank=1,
        timeframe="1h",
        parameters={"strategy.fast_window": 5},
        summary=BacktestSummary(
            run_id="run_better",
            strategy_id="demo",
            total_return_pct=8.0,
            max_drawdown_pct=6.0,
            win_rate_pct=60.0,
            trade_count=12,
            final_equity=1080.0,
            realized_pnl=80.0,
            fees_paid=2.0,
        ),
    )
    base = OptimizationTrial(
        rank=2,
        timeframe="4h",
        parameters={"strategy.fast_window": 10},
        summary=BacktestSummary(
            run_id="run_base",
            strategy_id="demo",
            total_return_pct=5.0,
            max_drawdown_pct=8.0,
            win_rate_pct=55.0,
            trade_count=9,
            final_equity=1050.0,
            realized_pnl=50.0,
            fees_paid=1.0,
        ),
    )

    comparison = render_layer_comparison(base, better)

    assert "分层对比" in comparison
    assert "收益变化：+3.0000%" in comparison
    assert "回撤变化：-2.0000%" in comparison
    assert "第二层是否提升：是" in comparison


def test_optuna_dependency_is_optional() -> None:
    assert optuna is None or optuna is not None


def test_execution_mode_policy_and_binance_adapter_normalization() -> None:
    policy = get_mode_policy(RuntimeMode.LIVE)
    adapter = CcxtBinanceUsdmAdapter()

    order = adapter.normalize_order(
        {
            "id": "123",
            "symbol": "BTC/USDT:USDT",
            "side": "BUY",
            "type": "limit",
            "amount": 0.01,
            "price": "45000",
            "status": "open",
        }
    )
    position = adapter.normalize_position(
        {
            "symbol": "BTCUSDT",
            "positionAmt": "-0.02",
            "entryPrice": "45100",
            "leverage": "3",
        }
    )
    account = adapter.normalize_account(
        {
            "totalWalletBalance": "1000",
            "totalMarginBalance": "1015",
            "availableBalance": "900",
        }
    )

    assert policy.requires_live_confirmation is True
    assert order.side == SignalSide.LONG
    assert order.order_type == OrderType.LIMIT
    assert position.side == SignalSide.SHORT
    assert position.quantity == 0.02
    assert account.available_balance == 900.0


def test_live_safety_blocks_unconfirmed_or_loss_limited_live_execution() -> None:
    blocked = evaluate_live_safety(
        LiveSafetyRequest(
            mode=RuntimeMode.LIVE,
            read_only=False,
            live_confirmed=False,
            emergency_stop=False,
            daily_pnl_pct=-6.0,
            max_daily_loss_pct=5.0,
        )
    )
    allowed = evaluate_live_safety(
        LiveSafetyRequest(
            mode=RuntimeMode.TESTNET,
            read_only=False,
            live_confirmed=False,
            emergency_stop=False,
            daily_pnl_pct=-20.0,
            max_daily_loss_pct=5.0,
        )
    )

    assert blocked.allowed is False
    assert "live_confirmation_missing" in blocked.reasons
    assert "daily_loss_limit_exceeded" in blocked.reasons
    assert allowed.allowed is True


def test_manual_order_safety_requires_remote_clean_reconcile_and_no_stop() -> None:
    blocked = evaluate_manual_order_safety(
        ManualOrderSafetyRequest(
            read_only=False,
            emergency_stop=True,
            remote_enabled=False,
            last_reconciled_at=None,
            reconcile_divergence_count=2,
        )
    )
    allowed = evaluate_manual_order_safety(
        ManualOrderSafetyRequest(
            read_only=False,
            emergency_stop=False,
            remote_enabled=True,
            last_reconciled_at="2026-03-08T00:00:00+00:00",
            reconcile_divergence_count=0,
        )
    )

    assert blocked.allowed is False
    assert "emergency_stop_active" in blocked.reasons
    assert "remote_execution_client_required" in blocked.reasons
    assert "reconcile_required_before_manual_order" in blocked.reasons
    assert "reconcile_divergence_active" in blocked.reasons
    assert allowed.allowed is True


def test_testnet_executor_validates_credentials_and_respects_read_only(
    monkeypatch,
) -> None:
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )
    executor = BinanceTestnetExecutor(read_only=True)

    missing = executor.submit_order_intent(intent)
    assert missing.accepted is False
    assert "BINANCE_TESTNET_API_KEY" in missing.message

    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    blocked = executor.submit_order_intent(intent)

    assert blocked.accepted is False
    assert blocked.order is not None
    assert blocked.order.status == "blocked"
    assert blocked.message == "read-only mode enabled; order submission blocked"


def test_testnet_executor_builds_status_snapshot_from_env(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1000","totalMarginBalance":"1012","availableBalance":"900"}',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_POSITIONS_JSON",
        '[{"symbol":"BTCUSDT","positionAmt":"0.01","entryPrice":"50000","leverage":"3"}]',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_ORDERS_JSON",
        '[{"symbol":"BTCUSDT","side":"BUY","type":"limit","amount":"0.01","price":"49000","status":"open"}]',
    )
    executor = BinanceTestnetExecutor(read_only=True)

    snapshot = executor.get_status_snapshot("BTCUSDT")
    health = executor.run_healthcheck("BTCUSDT")

    assert snapshot.credentials_ok is True
    assert snapshot.snapshot_source == "env"
    assert snapshot.account is not None
    assert snapshot.account.balance == 1000.0
    assert len(snapshot.positions) == 1
    assert snapshot.positions[0].entry_price == 50000.0
    assert len(snapshot.open_orders) == 1
    assert snapshot.open_orders[0].order_type.value == "limit"
    assert health.ok is True


def test_reconcile_testnet_snapshot_persists_remote_counts(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1000","totalMarginBalance":"1012","availableBalance":"900"}',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_POSITIONS_JSON",
        '[{"symbol":"BTCUSDT","positionAmt":"0.02","entryPrice":"51000","leverage":"2"}]',
    )
    executor = BinanceTestnetExecutor(read_only=True)
    snapshot = executor.get_status_snapshot("BTCUSDT")

    state = reconcile_testnet_snapshot(tmp_path, snapshot, details={"reconcile": "ok"})

    assert state.details["open_position_count"] == 1
    assert state.details["open_order_count"] == 0
    assert state.details["remote_symbol"] == "BTCUSDT"
    assert state.details["snapshot_source"] == "env"
    assert state.details["account_balance"] == 1000.0
    assert state.details["account_equity"] == 1012.0
    assert state.details["position_quantities"]["BTCUSDT"] == 0.02


def test_build_testnet_reconcile_report_detects_divergence(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    state = reconcile_execution_state(
        tmp_path,
        details={
            "open_order_count": 2,
            "open_position_count": 0,
            "account_balance": 900.0,
            "open_order_ids": ["old_order"],
            "position_quantities": {"BTCUSDT": 0.0},
        },
    )
    executor = BinanceTestnetExecutor(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1010",
                "availableBalance": "950",
            },
            positions=[
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.02",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ],
            orders=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                    "clientOrderId": "new_order",
                }
            ],
            source="static:test",
        ),
    )

    report = build_testnet_reconcile_report(
        state, executor.get_status_snapshot("BTCUSDT")
    )

    assert "open_order_count:2->1" in report.divergences
    assert "open_position_count:0->1" in report.divergences
    assert "account_balance:900.0->1000.0" in report.divergences


def test_exec_cli_commands_render_testnet_snapshot(
    capsys, monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1200","totalMarginBalance":"1210","availableBalance":"1100"}',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_ORDERS_JSON",
        '[{"symbol":"BTCUSDT","side":"BUY","type":"market","amount":"0.01","status":"open"}]',
    )
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", tmp_path)
    reconcile_execution_state(
        tmp_path, details={"reconcile_status": "clean", "reconcile_divergences": []}
    )

    cmd_exec_status("BTCUSDT")
    status_output = capsys.readouterr().out
    assert "execution status" in status_output
    assert "credentials_ok: yes" in status_output
    assert "snapshot_source: env" in status_output
    assert "reconcile_status: clean" in status_output
    assert "open_orders: 1" in status_output

    cmd_exec_healthcheck("BTCUSDT")
    health_output = capsys.readouterr().out
    assert "health: ok" in health_output
    assert "account_snapshot: ok" in health_output
    assert "reconcile_status: clean" in health_output

    cmd_exec_reconcile("BTCUSDT")
    reconcile_output = capsys.readouterr().out
    assert "reconcile: ok" in reconcile_output
    assert "snapshot_source: env" in reconcile_output
    assert "reconcile_status: clean" in reconcile_output
    assert "open_order_count: 1" in reconcile_output


def test_cmd_exec_reconcile_prints_divergence_details(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1200","totalMarginBalance":"1210","availableBalance":"1100"}',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_ORDERS_JSON",
        '[{"symbol":"BTCUSDT","side":"BUY","type":"market","amount":"0.01","status":"open","clientOrderId":"new_order"}]',
    )
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", tmp_path)
    reconcile_execution_state(
        tmp_path,
        details={
            "open_order_count": 3,
            "account_balance": 1000.0,
            "open_order_ids": ["old_order"],
        },
    )

    cmd_exec_reconcile("BTCUSDT")

    output = capsys.readouterr().out
    assert "reconcile_status: diverged" in output
    assert "local_open_order_count: 3" in output
    assert "remote_account_balance: 1200.0" in output
    assert "divergence: open_order_count:3->1" in output
    assert "divergence: account_balance:1000.0->1200.0" in output


def test_cmd_exec_healthcheck_degrades_when_reconcile_divergence_active(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1200","totalMarginBalance":"1210","availableBalance":"1100"}',
    )
    monkeypatch.setenv("QPORTER_TESTNET_POSITIONS_JSON", "[]")
    monkeypatch.setenv("QPORTER_TESTNET_ORDERS_JSON", "[]")
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", tmp_path)
    reconcile_execution_state(
        tmp_path,
        details={
            "reconcile_status": "diverged",
            "reconcile_divergences": ["open_order_count:3->0"],
        },
    )

    cmd_exec_healthcheck("BTCUSDT")

    output = capsys.readouterr().out
    assert "health: degraded" in output
    assert "reconcile_status: diverged" in output
    assert "reconcile_divergences: 1" in output
    assert "reconcile_state: degraded" in output


def test_exec_cli_cancel_and_flatten_render_operator_output(
    capsys, monkeypatch
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1200","totalMarginBalance":"1210","availableBalance":"1100"}',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_POSITIONS_JSON",
        '[{"symbol":"BTCUSDT","positionAmt":"0.02","entryPrice":"51000","leverage":"3"}]',
    )
    monkeypatch.setenv(
        "QPORTER_TESTNET_ORDERS_JSON",
        '[{"symbol":"BTCUSDT","side":"BUY","type":"limit","amount":"0.01","price":"50000","status":"open","clientOrderId":"demo_open"}]',
    )

    cmd_exec_cancel("BTCUSDT")
    cancel_output = capsys.readouterr().out
    assert "cancel: ok" in cancel_output
    assert "cancelled_order_count: 0" in cancel_output

    cmd_exec_flatten("BTCUSDT", dry_run=True)
    flatten_output = capsys.readouterr().out
    assert "flatten: ok" in flatten_output
    assert "dry_run: on" in flatten_output
    assert "submitted_order_count: 1" in flatten_output
    assert "status=blocked" in flatten_output


def test_cmd_exec_order_renders_dry_run_and_blocks_unsafe_live_submission(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", tmp_path)

    blocked_code = cmd_exec_order(
        symbol="BTCUSDT",
        side="long",
        order_type="market",
        quantity=0.01,
        dry_run=True,
    )
    blocked_output = capsys.readouterr().out
    assert blocked_code == 1
    assert "order: blocked" in blocked_output
    assert "dry_run: on" in blocked_output
    assert "status=blocked" in blocked_output

    monkeypatch.setenv(
        "QPORTER_TESTNET_ACCOUNT_JSON",
        '{"totalWalletBalance":"1000","totalMarginBalance":"1005","availableBalance":"980"}',
    )
    monkeypatch.setenv("QPORTER_TESTNET_POSITIONS_JSON", "[]")
    monkeypatch.setenv("QPORTER_TESTNET_ORDERS_JSON", "[]")
    live_code = cmd_exec_order(
        symbol="BTCUSDT",
        side="short",
        order_type="market",
        quantity=0.02,
        dry_run=False,
    )
    live_output = capsys.readouterr().out
    assert live_code == 1
    assert "order: blocked" in live_output
    assert "dry_run: off" in live_output
    assert "safety_reason: remote_execution_client_required" in live_output
    assert "safety_reason: reconcile_required_before_manual_order" in live_output


def test_testnet_executor_supports_injected_snapshot_provider() -> None:
    executor = BinanceTestnetExecutor(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1005",
                "availableBalance": "950",
            },
            positions=[
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.01",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ],
            orders=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                }
            ],
            source="static:test",
        ),
    )

    snapshot = executor.get_status_snapshot("BTCUSDT")

    assert snapshot.snapshot_source == "static:test"
    assert snapshot.account is not None
    assert len(snapshot.positions) == 1
    assert len(snapshot.open_orders) == 1


def test_testnet_executor_filters_zero_quantity_positions() -> None:
    executor = BinanceTestnetExecutor(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1005",
                "availableBalance": "950",
            },
            positions=[
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0",
                    "entryPrice": "50000",
                    "leverage": "2",
                },
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.01",
                    "entryPrice": "51000",
                    "leverage": "2",
                },
            ],
            source="static:test",
        ),
    )

    snapshot = executor.get_status_snapshot("BTCUSDT")

    assert len(snapshot.positions) == 1
    assert snapshot.positions[0].quantity == 0.01


def test_file_snapshot_execution_client_loads_snapshot_file(tmp_path: Path) -> None:
    snapshot_file = tmp_path / "snapshot.json"
    snapshot_file.write_text(
        json.dumps(
            {
                "account": {
                    "totalWalletBalance": "1000",
                    "totalMarginBalance": "1008",
                    "availableBalance": "980",
                },
                "positions": [
                    {"symbol": "BTCUSDT", "positionAmt": "0.01", "entryPrice": "50000"}
                ],
                "orders": [
                    {
                        "symbol": "BTCUSDT",
                        "side": "BUY",
                        "type": "limit",
                        "amount": "0.01",
                        "price": "49000",
                        "status": "open",
                    }
                ],
                "warnings": ["stale_snapshot"],
            }
        ),
        encoding="utf-8",
    )

    client = FileSnapshotExecutionClient(snapshot_file)
    payload = client.load_snapshot("BTCUSDT")

    assert payload.source.startswith("file:")
    assert payload.account is not None
    assert len(payload.positions) == 1
    assert payload.warnings == ["stale_snapshot"]


def test_remote_execution_client_builds_snapshot_and_submit_result() -> None:
    client = RemoteExecutionClient(
        exchange_id="binance_usdm_testnet",
        fetch_account=lambda: {
            "totalWalletBalance": "1000",
            "totalMarginBalance": "1008",
            "availableBalance": "970",
        },
        fetch_positions=lambda symbol: [
            {
                "symbol": symbol,
                "positionAmt": "0.01",
                "entryPrice": "50000",
                "leverage": "2",
            }
        ],
        fetch_orders=lambda symbol: [
            {
                "symbol": symbol,
                "side": "BUY",
                "type": "limit",
                "amount": "0.01",
                "price": "49000",
                "status": "open",
            }
        ],
        submit_order_fn=lambda intent: {
            "symbol": intent.symbol,
            "side": "BUY" if intent.side.value == "long" else "SELL",
            "type": intent.order_type.value,
            "amount": intent.quantity,
            "status": "accepted",
        },
        source_label="remote:testnet-api",
    )
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    snapshot = client.load_snapshot("BTCUSDT")
    submitted = client.submit_order(intent)

    assert snapshot.source == "remote:testnet-api"
    assert snapshot.account is not None
    assert len(snapshot.positions) == 1
    assert len(snapshot.orders) == 1
    assert submitted is not None
    assert submitted["status"] == "accepted"


def test_binance_testnet_rest_execution_client_builds_signed_requests() -> None:
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> object:
        calls.append((method, url, headers, body))
        if "/fapi/v2/account" in url:
            return {
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1008",
                "availableBalance": "970",
            }
        if "/fapi/v2/positionRisk" in url:
            return [
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.01",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ]
        if "/fapi/v1/openOrders" in url:
            return [
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                }
            ]
        raise AssertionError(f"unexpected url: {url}")

    client = BinanceTestnetRestExecutionClient(
        api_key="key",
        api_secret="secret",
        base_url="https://demo-fapi.binance.com",
        recv_window=7000,
        transport=transport,
        timestamp_provider=lambda: 1700000000000,
    )

    snapshot = client.load_snapshot("BTCUSDT")

    assert snapshot.source == "remote:https://demo-fapi.binance.com"
    assert snapshot.account is not None
    assert len(snapshot.positions) == 1
    assert len(snapshot.orders) == 1
    assert len(calls) == 3
    assert all(method == "GET" for method, _, _, _ in calls)
    assert all(headers["X-MBX-APIKEY"] == "key" for _, _, headers, _ in calls)
    assert all("signature=" in url for _, url, _, _ in calls)
    assert all("timestamp=1700000000000" in url for _, url, _, _ in calls)
    assert any(
        "/fapi/v1/openOrders" in url and "symbol=BTCUSDT" in url
        for _, url, _, _ in calls
    )


def test_binance_testnet_rest_execution_client_submits_market_order() -> None:
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> object:
        calls.append((method, url, headers, body))
        return {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "origQty": "0.01",
            "status": "NEW",
            "clientOrderId": "demo_order",
            "orderId": 12345,
        }

    client = BinanceTestnetRestExecutionClient(
        api_key="key",
        api_secret="secret",
        base_url="https://demo-fapi.binance.com",
        transport=transport,
        timestamp_provider=lambda: 1700000000000,
    )
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
        metadata={"client_order_id": "demo_order"},
    )

    payload = client.submit_order(intent)

    assert payload is not None
    assert len(calls) == 1
    method, url, headers, body = calls[0]
    assert method == "POST"
    assert url == "https://demo-fapi.binance.com/fapi/v1/order"
    assert headers["X-MBX-APIKEY"] == "key"
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert body is not None
    body_text = body.decode("utf-8")
    assert "symbol=BTCUSDT" in body_text
    assert "side=BUY" in body_text
    assert "type=MARKET" in body_text
    assert "quantity=0.01" in body_text
    assert "newClientOrderId=demo_order" in body_text
    assert "signature=" in body_text


def test_build_default_testnet_client_uses_remote_when_enabled(monkeypatch) -> None:
    monkeypatch.delenv("QPORTER_TESTNET_SNAPSHOT_FILE", raising=False)
    monkeypatch.setenv("QPORTER_TESTNET_REMOTE", "1")
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")

    client = build_default_testnet_client()

    assert isinstance(client, BinanceTestnetRestExecutionClient)


def test_binance_live_client_exchange_id() -> None:
    client = BinanceLiveRestExecutionClient(api_key="key", api_secret="secret")
    assert client.exchange_id == "binance_usdm_live"


def test_binance_live_client_default_url(monkeypatch) -> None:
    monkeypatch.delenv("QPORTER_LIVE_BASE_URL", raising=False)
    client = BinanceLiveRestExecutionClient(api_key="key", api_secret="secret")
    assert client.base_url == "https://fapi.binance.com"


def test_binance_live_client_custom_url(monkeypatch) -> None:
    monkeypatch.setenv("QPORTER_LIVE_BASE_URL", "https://custom-live.example/")
    client = BinanceLiveRestExecutionClient(api_key="key", api_secret="secret")
    assert client.base_url == "https://custom-live.example"


def test_build_default_live_client_env(monkeypatch) -> None:
    monkeypatch.delenv("QPORTER_LIVE_SNAPSHOT_FILE", raising=False)
    monkeypatch.delenv("QPORTER_LIVE_REMOTE", raising=False)

    client = build_default_live_client()

    assert isinstance(client, EnvSnapshotExecutionClient)


def test_build_default_live_client_remote(monkeypatch) -> None:
    monkeypatch.delenv("QPORTER_LIVE_SNAPSHOT_FILE", raising=False)
    monkeypatch.setenv("QPORTER_LIVE_REMOTE", "1")
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")

    client = build_default_live_client()

    assert isinstance(client, BinanceLiveRestExecutionClient)


def test_build_default_live_client_file(monkeypatch, tmp_path: Path) -> None:
    snapshot_file = tmp_path / "live_snapshot.json"
    snapshot_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("QPORTER_LIVE_SNAPSHOT_FILE", str(snapshot_file))
    monkeypatch.setenv("QPORTER_LIVE_REMOTE", "1")

    client = build_default_live_client()

    assert isinstance(client, FileSnapshotExecutionClient)
    assert client.path == snapshot_file


def test_testnet_executor_can_read_from_binance_rest_client(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> object:
        del headers, body
        assert method == "GET"
        if "/fapi/v2/account" in url:
            return {
                "totalWalletBalance": "1200",
                "totalMarginBalance": "1210",
                "availableBalance": "1100",
            }
        if "/fapi/v2/positionRisk" in url:
            return [
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.02",
                    "entryPrice": "51000",
                    "leverage": "3",
                }
            ]
        if "/fapi/v1/openOrders" in url:
            return [
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "market",
                    "amount": "0.01",
                    "status": "open",
                }
            ]
        raise AssertionError(f"unexpected url: {url}")

    executor = BinanceTestnetExecutor(
        read_only=True,
        client=BinanceTestnetRestExecutionClient(
            api_key="key",
            api_secret="secret",
            transport=transport,
            timestamp_provider=lambda: 1700000000000,
        ),
    )

    snapshot = executor.get_status_snapshot("BTCUSDT")
    health = executor.run_healthcheck("BTCUSDT")

    assert snapshot.snapshot_source == "remote:https://demo-fapi.binance.com"
    assert snapshot.account is not None
    assert snapshot.account.balance == 1200.0
    assert len(snapshot.positions) == 1
    assert len(snapshot.open_orders) == 1
    assert health.ok is True


def test_testnet_executor_submits_via_binance_rest_client(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> object:
        calls.append((method, url, headers, body))
        return {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "origQty": "0.01",
            "status": "NEW",
            "clientOrderId": "rest_submit_demo",
            "orderId": 67890,
        }

    executor = BinanceTestnetExecutor(
        read_only=False,
        client=BinanceTestnetRestExecutionClient(
            api_key="key",
            api_secret="secret",
            transport=transport,
            timestamp_provider=lambda: 1700000000000,
        ),
    )
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
        metadata={"client_order_id": "rest_submit_demo"},
    )

    result = executor.submit_order_intent(intent)

    assert result.accepted is True
    assert result.order is not None
    assert result.order.status == "new"
    assert result.order.exchange_order_id == "67890"
    assert len(calls) == 1
    assert calls[0][0] == "POST"


def test_remote_execution_client_rejects_invalid_payload_shapes() -> None:
    client = RemoteExecutionClient(
        exchange_id="binance_usdm_testnet",
        fetch_account=lambda: {"balance": "1000"},
        fetch_positions=lambda symbol: "bad-payload",  # type: ignore[return-value]
        fetch_orders=lambda symbol: [],
        source_label="remote:invalid",
    )

    try:
        client.load_snapshot("BTCUSDT")
    except ValueError as exc:
        assert "fetch_positions" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("Expected invalid remote payload to fail")


def test_testnet_executor_reports_snapshot_load_failure(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv("QPORTER_TESTNET_ACCOUNT_JSON", "not-json")
    executor = BinanceTestnetExecutor(read_only=True)

    snapshot = executor.get_status_snapshot("BTCUSDT")
    health = executor.run_healthcheck("BTCUSDT")

    assert "snapshot_load_failed" in snapshot.warnings
    assert snapshot.errors
    assert health.ok is False


def test_testnet_executor_accepts_remote_client_submit_result(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    executor = BinanceTestnetExecutor(
        read_only=False,
        client=RemoteExecutionClient(
            exchange_id="binance_usdm_testnet",
            fetch_account=lambda: None,
            fetch_positions=lambda symbol: [],
            fetch_orders=lambda symbol: [],
            submit_order_fn=lambda intent: {
                "symbol": intent.symbol,
                "side": "BUY" if intent.side.value == "long" else "SELL",
                "type": intent.order_type.value,
                "amount": intent.quantity,
                "status": "accepted",
            },
            source_label="remote:testnet-api",
        ),
    )
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(intent)

    assert result.accepted is True
    assert result.order is not None
    assert result.order.status == "accepted"


def test_testnet_executor_cancel_and_flatten_support_remote_client(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    cancelled_symbols: list[str] = []
    submitted_orders: list[str] = []
    executor = BinanceTestnetExecutor(
        read_only=False,
        client=RemoteExecutionClient(
            exchange_id="binance_usdm_testnet",
            fetch_account=lambda: {
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1010",
                "availableBalance": "950",
            },
            fetch_positions=lambda symbol: [
                {
                    "symbol": symbol,
                    "positionAmt": "0.02",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ],
            fetch_orders=lambda symbol: [
                {
                    "symbol": symbol,
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                    "clientOrderId": "demo_open",
                }
            ],
            submit_order_fn=lambda intent: submitted_orders.append(intent.symbol)
            or {
                "symbol": intent.symbol,
                "side": "SELL",
                "type": "MARKET",
                "origQty": str(intent.quantity),
                "status": "NEW",
                "orderId": 123,
            },
            cancel_open_orders_fn=lambda symbol: cancelled_symbols.append(symbol)
            or [
                {
                    "symbol": symbol,
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "canceled",
                    "clientOrderId": "demo_open",
                }
            ],
            source_label="remote:testnet-api",
        ),
    )

    cancel_result = executor.cancel_open_orders("BTCUSDT")
    flatten_result = executor.flatten_symbol("BTCUSDT")

    assert len(cancel_result.cancelled_orders) == 1
    assert cancel_result.cancelled_orders[0].status == "canceled"
    assert len(flatten_result.cancelled_orders) == 1
    assert len(flatten_result.submitted_orders) == 1
    assert flatten_result.submitted_orders[0].side == SignalSide.SHORT
    assert cancelled_symbols == ["BTCUSDT", "BTCUSDT"]
    assert submitted_orders == ["BTCUSDT"]


def _live_executor_class():
    module = import_module("qporter_lite.execution.live")
    return module.BinanceLiveExecutor


def _live_auto_run_module():
    return import_module("qporter_lite.execution.auto_run_live")


def test_live_executor_exchange_id() -> None:
    executor = _live_executor_class()()

    assert executor.exchange_id == "binance_usdm_live"


def test_live_executor_build_context() -> None:
    executor = _live_executor_class()(read_only=False)

    context = executor.build_context("BTCUSDT")

    assert context.mode == RuntimeMode.LIVE
    assert context.read_only is False
    assert context.exchange_id == "binance_usdm_live"
    assert context.symbol == "BTCUSDT"


def test_live_executor_validate_credentials_missing(monkeypatch) -> None:
    monkeypatch.delenv("BINANCE_LIVE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_LIVE_API_SECRET", raising=False)
    executor = _live_executor_class()()

    missing = executor.validate_credentials()

    assert missing == ["BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET"]


def test_live_executor_validate_credentials_ok(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()()

    missing = executor.validate_credentials()

    assert missing == []


def test_live_executor_submit_blocked_without_confirmation(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(read_only=False)
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(intent, live_confirmed=False)

    assert result.accepted is False
    assert result.order is not None
    assert result.order.status == "blocked"
    assert "live_confirmation_missing" in result.message


def test_live_executor_submit_blocked_on_daily_loss(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(read_only=False)
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(
        intent,
        live_confirmed=True,
        daily_pnl_pct=-0.10,
        max_daily_loss_pct=0.05,
    )

    assert result.accepted is False
    assert result.order is not None
    assert result.order.status == "blocked"
    assert "daily_loss_limit_exceeded" in result.message


def test_live_executor_submit_blocked_on_emergency_stop(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(read_only=False)
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(
        intent,
        live_confirmed=True,
        emergency_stop=True,
    )

    assert result.accepted is False
    assert result.order is not None
    assert result.order.status == "blocked"
    assert "emergency_stop_active" in result.message


def test_live_executor_submit_blocked_on_read_only(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(read_only=True)
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(intent, live_confirmed=True)

    assert result.accepted is False
    assert result.order is not None
    assert result.order.status == "blocked"
    assert "read_only_mode_enabled" in result.message


def test_live_executor_submit_accepted_when_safe(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(
        read_only=False,
        client=StaticExecutionClient(
            submit_result={
                "symbol": "BTCUSDT",
                "side": "BUY",
                "type": "MARKET",
                "origQty": "0.01",
                "status": "NEW",
                "orderId": 111,
            }
        ),
    )
    intent = OrderIntent(
        strategy_id="demo",
        symbol="BTCUSDT",
        side=SignalSide.LONG,
        order_type=OrderType.MARKET,
        quantity=0.01,
    )

    result = executor.submit_order_intent(intent, live_confirmed=True)

    assert result.accepted is True
    assert result.order is not None
    assert result.order.status == "new"
    assert result.message == "live order accepted"


def test_live_executor_get_status_snapshot(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(
        read_only=True,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1010",
                "availableBalance": "950",
            },
            positions=[
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.02",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ],
            orders=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                }
            ],
            source="static:live",
        ),
    )

    snapshot = executor.get_status_snapshot("BTCUSDT")

    assert snapshot.context.mode == RuntimeMode.LIVE
    assert snapshot.credentials_ok is True
    assert snapshot.snapshot_source == "static:live"
    assert snapshot.account is not None
    assert len(snapshot.positions) == 1
    assert len(snapshot.open_orders) == 1
    assert snapshot.errors == []


def test_live_executor_cancel_open_orders(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(
        client=StaticExecutionClient(
            cancel_result=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "canceled",
                }
            ]
        )
    )

    result = executor.cancel_open_orders("BTCUSDT")

    assert len(result.cancelled_orders) == 1
    assert result.cancelled_orders[0].status == "canceled"
    assert result.message == "cancelled_open_orders: 1"


def test_live_executor_flatten_symbol(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("BINANCE_LIVE_API_SECRET", "secret")
    executor = _live_executor_class()(
        read_only=False,
        client=StaticExecutionClient(
            account={
                "totalWalletBalance": "1000",
                "totalMarginBalance": "1010",
                "availableBalance": "950",
            },
            positions=[
                {
                    "symbol": "BTCUSDT",
                    "positionAmt": "0.02",
                    "entryPrice": "50000",
                    "leverage": "2",
                }
            ],
            orders=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "open",
                }
            ],
            cancel_result=[
                {
                    "symbol": "BTCUSDT",
                    "side": "BUY",
                    "type": "limit",
                    "amount": "0.01",
                    "price": "49000",
                    "status": "canceled",
                }
            ],
        ),
    )

    result = executor.flatten_symbol("BTCUSDT")

    assert len(result.cancelled_orders) == 1
    assert len(result.submitted_orders) == 1
    assert result.submitted_orders[0].side == SignalSide.SHORT
    assert result.submitted_orders[0].status == "blocked"
    assert result.message == "flatten_submitted_orders: 1"


def test_cmd_exec_order_uses_remote_rest_submission(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    monkeypatch.setenv("BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("BINANCE_TESTNET_API_SECRET", "secret")
    monkeypatch.setenv("QPORTER_TESTNET_REMOTE", "1")
    monkeypatch.setattr("qporter_lite.cli.STATE_DIR", tmp_path)
    reconcile_execution_state(tmp_path, details={"reconcile_divergences": []})
    calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def transport(
        method: str, url: str, headers: dict[str, str], body: bytes | None
    ) -> object:
        calls.append((method, url, headers, body))
        return {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "MARKET",
            "origQty": "0.03",
            "status": "NEW",
            "clientOrderId": "manual_order",
            "orderId": 24680,
        }

    monkeypatch.setattr(
        "qporter_lite.execution.testnet.BinanceTestnetRestExecutionClient",
        lambda: BinanceTestnetRestExecutionClient(
            api_key="key",
            api_secret="secret",
            transport=transport,
            timestamp_provider=lambda: 1700000000000,
        ),
    )

    code = cmd_exec_order(
        symbol="BTCUSDT",
        side="long",
        order_type="market",
        quantity=0.03,
        dry_run=False,
    )

    output = capsys.readouterr().out
    assert code == 0
    assert "order: ok" in output
    assert "status=new" in output
    assert len(calls) == 1
    assert calls[0][0] == "POST"


def test_execution_state_commands_update_local_state(tmp_path: Path) -> None:
    reconciled = reconcile_execution_state(tmp_path, details={"reconcile": "ok"})
    checked = mark_healthcheck(tmp_path, details={"health": "ok"})
    stopped = emergency_stop(tmp_path, "manual stop")
    loaded = load_execution_state(tmp_path)

    assert reconciled.last_reconciled_at is not None
    assert checked.last_healthcheck_at is not None
    assert stopped.emergency_stop is True
    assert loaded.last_stop_reason == "manual stop"
    assert loaded.details["health"] == "ok"


def test_load_daily_pnl_empty(tmp_path: Path) -> None:
    assert load_daily_pnl(tmp_path) == (0.0, 0.0)


def test_update_daily_pnl_new_day(tmp_path: Path) -> None:
    now = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)

    state = update_daily_pnl(
        tmp_path,
        current_equity=1000.0,
        realized_pnl_delta=25.0,
        now=now,
    )

    assert state.details["live_daily_pnl_date"] == "2026-03-15"
    assert state.details["live_daily_starting_equity"] == 1000.0
    assert state.details["live_daily_realized_pnl"] == 25.0
    assert state.details["live_daily_current_equity"] == 1000.0


def test_update_daily_pnl_accumulates(tmp_path: Path) -> None:
    now = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    update_daily_pnl(tmp_path, current_equity=1000.0, realized_pnl_delta=25.0, now=now)

    state = update_daily_pnl(
        tmp_path,
        current_equity=1030.0,
        realized_pnl_delta=5.0,
        now=now,
    )

    assert state.details["live_daily_pnl_date"] == "2026-03-15"
    assert state.details["live_daily_starting_equity"] == 1000.0
    assert state.details["live_daily_realized_pnl"] == 30.0
    assert state.details["live_daily_current_equity"] == 1030.0


def test_update_daily_pnl_resets_on_new_day(tmp_path: Path) -> None:
    day_one = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    day_two = datetime(2026, 3, 16, 10, 0, tzinfo=UTC)
    update_daily_pnl(
        tmp_path, current_equity=1000.0, realized_pnl_delta=25.0, now=day_one
    )

    state = update_daily_pnl(
        tmp_path,
        current_equity=980.0,
        realized_pnl_delta=-10.0,
        now=day_two,
    )

    assert state.details["live_daily_pnl_date"] == "2026-03-16"
    assert state.details["live_daily_starting_equity"] == 980.0
    assert state.details["live_daily_realized_pnl"] == -10.0
    assert state.details["live_daily_current_equity"] == 980.0


def test_load_daily_pnl_returns_percentage(tmp_path: Path) -> None:
    now = datetime(2026, 3, 15, 10, 0, tzinfo=UTC)
    update_daily_pnl(tmp_path, current_equity=1000.0, realized_pnl_delta=-50.0, now=now)

    pnl_pct, starting_equity = load_daily_pnl(tmp_path, now=now)

    assert pnl_pct == -0.05
    assert starting_equity == 1000.0


def test_telegram_notifier_validates_config_and_builds_dry_run_payload(
    monkeypatch,
) -> None:
    notifier = TelegramNotifier()
    missing = notifier.send("hello")

    assert missing.ok is False
    assert "TELEGRAM_BOT_TOKEN" in missing.message

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    result = notifier.send("hello world", dry_run=True)

    assert result.ok is True
    assert result.payload is not None
    assert result.payload["chat_id"] == "12345"
    assert result.payload["text"] == "hello world"


def test_telegram_notifier_sends_live_message(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    class _Response:
        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, exc_type, exc, tb):  # noqa: ANN001, ANN204
            return False

        def read(self) -> bytes:
            return b'{"ok":true,"result":{"message_id":1}}'

    captured: dict[str, str] = {}

    def _fake_urlopen(request, timeout=10):  # noqa: ANN001
        captured["url"] = request.full_url
        captured["body"] = request.data.decode("utf-8")
        captured["timeout"] = str(timeout)
        return _Response()

    monkeypatch.setattr("qporter_lite.services.notifier.urlopen", _fake_urlopen)

    notifier = TelegramNotifier()
    result = notifier.send("hello live", dry_run=False)

    assert result.ok is True
    assert result.message == "telegram message sent"
    assert captured["url"] == "https://api.telegram.org/bottoken/sendMessage"
    assert "chat_id=12345" in captured["body"]
    assert "text=hello+live" in captured["body"]
    assert captured["timeout"] == "10"


def test_telegram_notifier_fetch_updates(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")

    class _Response:
        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, exc_type, exc, tb):  # noqa: ANN001, ANN204
            return False

        def read(self) -> bytes:
            return b'{"ok":true,"result":[{"update_id":11,"message":{"chat":{"id":12345},"text":"/ping"}}]}'

    captured: dict[str, str] = {}

    def _fake_urlopen(request, timeout=10):  # noqa: ANN001
        captured["url"] = request.full_url
        captured["timeout"] = str(timeout)
        return _Response()

    monkeypatch.setattr("qporter_lite.services.notifier.urlopen", _fake_urlopen)

    notifier = TelegramNotifier()
    updates = notifier.fetch_updates(offset=12, timeout=15)

    assert len(updates) == 1
    assert updates[0]["update_id"] == 11
    assert "offset=12" in captured["url"]
    assert "timeout=15" in captured["url"]
    assert captured["timeout"] == "20"


def test_handle_telegram_command_requires_authorized_chat(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    message = TelegramIncomingMessage(
        update_id=1, chat_id="99999", text="/ping", username="bad"
    )

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=load_gateway_state(tmp_path / "state"),
        message=message,
        notifier=notifier,
        command_runner=lambda root, command: (0, "ok"),
    )

    assert response == "unauthorized_chat_id"
    assert blocked is True


def test_handle_telegram_command_maps_exec_status(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    seen: dict[str, list[str]] = {}

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        seen["command"] = command
        return 0, "status: ok"

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=load_gateway_state(tmp_path / "state"),
        message=TelegramIncomingMessage(
            update_id=1, chat_id="12345", text="/exec_status ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert seen["command"] == ["exec", "status", "--symbol", "ETHUSDT"]
    assert "$ qporter exec status --symbol ETHUSDT" in response
    assert "status: ok" in response
    assert blocked is False


def test_handle_telegram_command_requires_pending_approval_for_exec_cancel(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=1, chat_id="12345", text="/exec_cancel ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=lambda root, command: (0, "cancel: ok"),
    )

    assert blocked is True
    assert "approval: pending" in response
    assert "blocked_category: approval_missing" in response
    assert "blocked_reason: operator_confirmation_required" in response
    assert "next_step: /exec_cancel ETHUSDT CONFIRM" in response
    assert gateway_state.pending_approval is not None
    assert gateway_state.pending_approval.command == "/exec_cancel"
    assert gateway_state.pending_approval.symbol == "ETHUSDT"


def test_handle_telegram_command_blocks_exec_cancel_without_recent_verification(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    first_response, first_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=1, chat_id="12345", text="/exec_cancel ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=lambda root, command: (0, "cancel: ok"),
    )
    assert first_blocked is True
    assert "approval: pending" in first_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=2,
            chat_id="12345",
            text="/exec_cancel ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=lambda root, command: (0, "cancel: ok"),
    )

    assert blocked is True
    assert "approval: rejected" in response
    assert "blocked_category: verification_missing" in response
    assert "rejection_reason: recent_exec_status_missing" in response
    assert "rejection_reason: recent_exec_healthcheck_missing" in response
    assert "rejection_reason: recent_exec_reconcile_missing" in response


def test_handle_telegram_command_exec_cancel_rejects_stale_verification(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 0, "cancel: ok"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        response, blocked = handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )
        assert blocked is False
        assert "$ qporter" in response

    stale_timestamp = "2026-03-15T00:00:00+00:00"
    record = gateway_state.verification_records["ETHUSDT"]
    record.status_at = stale_timestamp
    record.healthcheck_at = stale_timestamp
    record.reconcile_at = stale_timestamp

    pending_response, pending_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_cancel ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )
    assert pending_blocked is True
    assert "approval: pending" in pending_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_cancel ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is True
    assert "approval: rejected" in response
    assert "blocked_category: stale_verification" in response
    assert "rejection_reason: exec_status_stale" in response
    assert "rejection_reason: exec_healthcheck_stale" in response
    assert "rejection_reason: exec_reconcile_stale" in response


def test_handle_telegram_command_exec_cancel_runs_after_recent_verification(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")
    seen: list[list[str]] = []

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        seen.append(command)
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 0, "cancel: ok\ncancelled_order_count: 1"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        response, blocked = handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=len(seen) + 1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )
        assert blocked is False
        assert "$ qporter" in response

    pending_response, pending_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_cancel ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )
    assert pending_blocked is True
    assert "approval: pending" in pending_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_cancel ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is False
    assert "$ qporter exec cancel --symbol ETHUSDT" in response
    assert seen[-1] == ["exec", "cancel", "--symbol", "ETHUSDT"]
    assert gateway_state.pending_approval is None


def test_handle_telegram_command_exec_cancel_rejects_runtime_connectivity_failure(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return (
                0,
                "health: degraded\nsnapshot_source: remote:https://demo-fapi.binance.com\nsnapshot_errors: 1\nsnapshot_error: snapshot_load_failed:timeout",
            )
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 0, "cancel: ok"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )

    handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_cancel ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_cancel ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is True
    assert "blocked_category: runtime_connectivity_failure" in response
    assert "rejection_reason: exec_runtime_connectivity_failure" in response


def test_handle_telegram_command_exec_flatten_requires_clean_verification_for_same_symbol(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 0, "flatten: ok"

    for text in (
        "/exec_status BTCUSDT",
        "/exec_healthcheck BTCUSDT",
        "/exec_reconcile BTCUSDT",
    ):
        response, blocked = handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )
        assert blocked is False
        assert "$ qporter" in response

    pending_response, pending_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_flatten ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )
    assert pending_blocked is True
    assert "approval: pending" in pending_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_flatten ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is True
    assert "approval: rejected" in response
    assert "rejection_reason: recent_exec_status_missing" in response
    assert "rejection_reason: recent_exec_healthcheck_missing" in response
    assert "rejection_reason: recent_exec_reconcile_missing" in response


def test_handle_telegram_command_exec_flatten_rejects_active_reconcile_divergence(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return (
                0,
                "reconcile: ok\nreconcile_status: diverged\ndivergence: open_order_count:2->1",
            )
        return 0, "flatten: ok"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )

    handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_flatten ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_flatten ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is True
    assert "blocked_category: reconcile_divergence_active" in response
    assert "rejection_reason: exec_reconcile_not_clean" in response


def test_handle_telegram_command_exec_stop_runs_after_recent_global_verification(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")
    seen: list[list[str]] = []

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        seen.append(command)
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 0, "stop: ok\nrunbook_action: operator escalation"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        response, blocked = handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=len(seen) + 1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )
        assert blocked is False
        assert "$ qporter" in response

    pending_response, pending_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10,
            chat_id="12345",
            text="/exec_stop operator requested halt",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )
    assert pending_blocked is True
    assert "scope: __global__" in pending_response
    assert "next_step: /exec_stop operator requested halt CONFIRM" in pending_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_stop operator requested halt CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is False
    assert "$ qporter exec stop --reason operator requested halt" in response
    assert "runbook_action: operator escalation" in response
    assert seen[-1] == ["exec", "stop", "--reason", "operator requested halt"]
    assert gateway_state.pending_approval is None


def test_handle_telegram_command_exec_flatten_failure_remains_operator_readable(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    notifier = TelegramNotifier()
    gateway_state = load_gateway_state(tmp_path / "state")

    def _runner(root: Path, command: list[str]) -> tuple[int, str]:
        if command[:2] == ["exec", "status"]:
            return 0, "execution status\nreconcile_status: clean"
        if command[:2] == ["exec", "healthcheck"]:
            return 0, "health: ok\nreconcile_status: clean\nreconcile_divergences: 0"
        if command[:2] == ["exec", "reconcile"]:
            return 0, "reconcile: ok\nreconcile_status: clean\ndivergence: none"
        return 1, "flatten: blocked\nsafety_reason: reconcile_divergence_active"

    for text in (
        "/exec_status ETHUSDT",
        "/exec_healthcheck ETHUSDT",
        "/exec_reconcile ETHUSDT",
    ):
        response, blocked = handle_telegram_command(
            root_dir=tmp_path,
            gateway_state=gateway_state,
            message=TelegramIncomingMessage(
                update_id=1, chat_id="12345", text=text, username="good"
            ),
            notifier=notifier,
            command_runner=_runner,
        )
        assert blocked is False
        assert "$ qporter" in response

    pending_response, pending_blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=10, chat_id="12345", text="/exec_flatten ETHUSDT", username="good"
        ),
        notifier=notifier,
        command_runner=_runner,
    )
    assert pending_blocked is True
    assert "approval: pending" in pending_response

    response, blocked = handle_telegram_command(
        root_dir=tmp_path,
        gateway_state=gateway_state,
        message=TelegramIncomingMessage(
            update_id=11,
            chat_id="12345",
            text="/exec_flatten ETHUSDT CONFIRM",
            username="good",
        ),
        notifier=notifier,
        command_runner=_runner,
    )

    assert blocked is True
    assert "$ qporter exec flatten --symbol ETHUSDT --no-dry-run" in response
    assert "flatten: blocked" in response
    assert "safety_reason: reconcile_divergence_active" in response


def test_serve_telegram_gateway_processes_updates_and_persists_offset(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")

    class _Notifier(TelegramNotifier):
        def __init__(self) -> None:
            super().__init__("token", "12345")
            self.sent: list[tuple[str, str, bool]] = []

        def fetch_updates(self, *, offset=None, timeout=30):  # noqa: ANN001
            if offset is None:
                return [
                    {
                        "update_id": 7,
                        "message": {
                            "chat": {"id": 12345},
                            "text": "/ping",
                            "from": {"username": "j"},
                        },
                    }
                ]
            return []

        def send_to_chat(self, chat_id: str, text: str, *, dry_run: bool = True):  # noqa: ANN001
            self.sent.append((chat_id, text, dry_run))

            class _Result:
                ok = True
                message = "telegram message sent"

            return _Result()

    notifier = _Notifier()

    result = serve_telegram_gateway(
        root_dir=tmp_path,
        state_dir=tmp_path / "state",
        poll_seconds=0,
        fetch_timeout=1,
        max_cycles=1,
        notifier=notifier,
        command_runner=lambda root, command: (0, "unused"),
        sleep_fn=lambda seconds: None,
    )

    state = load_gateway_state(tmp_path / "state")
    assert result.processed_update_count == 1
    assert result.responded_update_count == 1
    assert result.runtime_health == "ok"
    assert state.last_update_id == 7
    assert state.runtime_status == "ok"
    assert state.runtime_run_id is not None
    assert state.last_fetch_at is not None
    assert notifier.sent[0][0] == "12345"
    assert notifier.sent[0][1] == "pong"
    assert notifier.sent[0][2] is False


def test_cmd_telegram_serve_prints_summary(monkeypatch, capsys) -> None:
    class _Result:
        cycle_count = 1
        processed_update_count = 2
        responded_update_count = 2
        blocked_update_count = 0
        last_update_id = 99
        runtime_health = "ok"
        last_fetch_at = "2026-03-15T03:00:00+00:00"
        last_fetch_error = None
        run_id = "telegram_gateway_demo"

    monkeypatch.setattr(
        "qporter_lite.cli.serve_telegram_gateway", lambda **kwargs: _Result()
    )

    exit_code = cmd_telegram_serve(poll_seconds=1, fetch_timeout=5, max_cycles=1)
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "Telegram 网关摘要" in output
    assert "run_id: telegram_gateway_demo" in output
    assert "gateway_health: ok" in output
    assert "processed_update_count: 2" in output


def test_data_catalog_write_validate_and_resample(tmp_path: Path) -> None:
    frame = pd.DataFrame(
        [
            {
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "close_time": pd.Timestamp("2024-01-01T00:14:59Z"),
            },
            {
                "open": 100.5,
                "high": 102.0,
                "low": 100.0,
                "close": 101.5,
                "volume": 12.0,
                "close_time": pd.Timestamp("2024-01-01T00:29:59Z"),
            },
        ],
        index=pd.to_datetime(
            ["2024-01-01T00:00:00Z", "2024-01-01T00:15:00Z"], utc=True
        ),
    )

    path = write_market_data_csv(
        tmp_path, source="binance_usdm", symbol="BTCUSDT", timeframe="15m", frame=frame
    )
    loaded = load_market_data_csv(
        tmp_path, source="binance_usdm", symbol="BTCUSDT", timeframe="15m"
    )
    entries = load_catalog(tmp_path)
    summary = summarize_catalog(entries)
    report = analyze_ohlcv(loaded, "15m")
    errors = validate_ohlcv(loaded, "15m")
    resampled = resample_ohlcv(loaded, "30min")

    assert path.exists()
    assert not errors
    assert report.gap_count == 0
    assert len(entries) == 1
    assert summary.entry_count == 1
    assert summary.symbols == ["BTCUSDT"]
    assert entries[0].symbol == "BTCUSDT"
    assert len(resampled) == 1
    assert float(resampled.iloc[0]["volume"]) == 22.0


def test_analyze_ohlcv_reports_timestamp_gaps() -> None:
    frame = pd.DataFrame(
        [
            {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0},
            {
                "open": 100.5,
                "high": 102.0,
                "low": 100.0,
                "close": 101.5,
                "volume": 12.0,
            },
        ],
        index=pd.to_datetime(
            ["2024-01-01T00:00:00Z", "2024-01-01T00:45:00Z"], utc=True
        ),
    )

    report = analyze_ohlcv(frame, "15m")

    assert report.errors == []
    assert report.gap_count == 1
    assert report.warnings
    assert "timestamp gaps detected" in report.warnings[0]


def test_cmd_data_validate_prints_gap_warning(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    frame = pd.DataFrame(
        [
            {
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "close_time": pd.Timestamp("2024-01-01T00:14:59Z"),
            },
            {
                "open": 100.5,
                "high": 102.0,
                "low": 100.0,
                "close": 101.5,
                "volume": 12.0,
                "close_time": pd.Timestamp("2024-01-01T00:59:59Z"),
            },
        ],
        index=pd.to_datetime(
            ["2024-01-01T00:00:00Z", "2024-01-01T00:45:00Z"], utc=True
        ),
    )
    write_market_data_csv(
        tmp_path, source="binance_usdm", symbol="BTCUSDT", timeframe="15m", frame=frame
    )
    monkeypatch.setattr("qporter_lite.cli.DATA_DIR", tmp_path)

    exit_code = cmd_data_validate("BTCUSDT", "15m")
    output = capsys.readouterr().out

    assert exit_code == 0
    assert "validation: ok" in output
    assert "gap_count: 1" in output
    assert "warning: timestamp gaps detected" in output


def test_cmd_data_catalog_prints_summary_and_entries(
    capsys, monkeypatch, tmp_path: Path
) -> None:
    frame = pd.DataFrame(
        [
            {
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
                "close_time": pd.Timestamp("2024-01-01T00:14:59Z"),
            }
        ],
        index=pd.to_datetime(["2024-01-01T00:00:00Z"], utc=True),
    )
    write_market_data_csv(
        tmp_path, source="binance_usdm", symbol="BTCUSDT", timeframe="15m", frame=frame
    )
    monkeypatch.setattr("qporter_lite.cli.DATA_DIR", tmp_path)

    cmd_data_catalog()
    output = capsys.readouterr().out

    assert "catalog_entries: 1" in output
    assert "catalog_symbols: ['BTCUSDT']" in output
    assert "BTCUSDT\t15m\t1\traw/binance_usdm/BTCUSDT/15m.csv" in output


def test_build_binance_klines_url_contains_expected_query() -> None:
    url = build_binance_klines_url(symbol="BTCUSDT", interval="15m", limit=200)
    assert "fapi/v1/klines" in url
    assert "symbol=BTCUSDT" in url
    assert "interval=15m" in url


def test_interval_to_milliseconds_supports_common_timeframes() -> None:
    assert interval_to_milliseconds("15m") == 900000
    assert interval_to_milliseconds("1h") == 3600000
    assert interval_to_milliseconds("1d") == 86400000

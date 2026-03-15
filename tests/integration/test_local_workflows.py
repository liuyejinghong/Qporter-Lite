from __future__ import annotations

from pathlib import Path

import pandas as pd

from qporter_lite.backtest.broker import BrokerSimulator
from qporter_lite.backtest.engine import BacktestEngine
from qporter_lite.backtest.metrics import calculate_summary
from qporter_lite.backtest.report import render_backtest_summary_text, write_report
from qporter_lite.core.enums import RuntimeMode
from qporter_lite.core.models import StrategyRuntimeConfig
from qporter_lite.data.catalog import load_catalog
from qporter_lite.data.ingestion import load_market_data_csv, write_market_data_csv
from qporter_lite.data.resample import resample_ohlcv, validate_ohlcv
from qporter_lite.optimize.runner import render_optimization_leaderboard, run_timeframe_grid_search
from qporter_lite.strategy import build_strategy


def _build_sample_15m_frame() -> pd.DataFrame:
    index = pd.date_range("2024-01-01", periods=400, freq="15min", tz="UTC")
    closes = []
    price = 100.0
    for idx, _ in enumerate(index):
        if idx < 150:
            price += 0.3
        elif idx < 260:
            price -= 0.25
        else:
            price += 0.35
        closes.append(price)

    frame = pd.DataFrame(index=index)
    frame["close"] = closes
    frame["open"] = frame["close"].shift(1).fillna(frame["close"])
    frame["high"] = frame[["open", "close"]].max(axis=1) + 0.2
    frame["low"] = frame[["open", "close"]].min(axis=1) - 0.2
    frame["volume"] = 10.0
    frame["close_time"] = frame.index + pd.Timedelta(minutes=14, seconds=59)
    return frame[["open", "high", "low", "close", "volume", "close_time"]]


def test_local_data_backtest_and_report_workflow(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    frame_15m = _build_sample_15m_frame()
    write_market_data_csv(data_dir, source="binance_usdm", symbol="BTCUSDT", timeframe="15m", frame=frame_15m)
    frame_1h = resample_ohlcv(frame_15m, "1h")
    write_market_data_csv(data_dir, source="binance_usdm", symbol="BTCUSDT", timeframe="1h", frame=frame_1h)

    loaded_1h = load_market_data_csv(data_dir, source="binance_usdm", symbol="BTCUSDT", timeframe="1h")
    errors = validate_ohlcv(loaded_1h)
    catalog = load_catalog(data_dir)

    config = StrategyRuntimeConfig(
        strategy_id="sma_cross",
        symbol="BTCUSDT",
        timeframe="1h",
        mode=RuntimeMode.BACKTEST,
        parameters={"fast_window": 5, "slow_window": 12, "quantity": 1.0},
    )
    strategy = build_strategy("sma_cross", config)
    engine = BacktestEngine(broker=BrokerSimulator(initial_cash=1000.0, fee_rate=0.0, slippage_bps=0.0))
    loaded_1h.attrs["symbol"] = "BTCUSDT"
    result = engine.run(strategy, loaded_1h, config, warmup_bars=0)
    summary = calculate_summary(result, initial_cash=1000.0)
    narrative = render_backtest_summary_text(
        summary=summary,
        bars_processed=result.bars_processed,
        evaluation_start=str(loaded_1h.index.min()),
        evaluation_end=str(loaded_1h.index.max()),
        warmup_bars=strategy.warmup_bars,
        report_path="artifacts/backtests/test.json",
    )
    report_path = write_report(tmp_path / "artifacts" / "backtests", result, summary, narrative=narrative)

    assert not errors
    assert len(catalog) == 2
    assert summary.trade_count > 0
    assert report_path.exists()
    assert report_path.with_suffix(".summary.txt").exists()


def test_local_optimize_workflow_can_rank_timeframes(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    frame_15m = _build_sample_15m_frame()
    frame_1h = resample_ohlcv(frame_15m, "1h")
    frame_4h = resample_ohlcv(frame_15m, "4h")
    frame_1d = resample_ohlcv(frame_15m, "1d")

    for timeframe, frame in {
        "15m": frame_15m,
        "1h": frame_1h,
        "4h": frame_4h,
        "1d": frame_1d,
    }.items():
        write_market_data_csv(data_dir, source="binance_usdm", symbol="BTCUSDT", timeframe=timeframe, frame=frame)

    result = run_timeframe_grid_search(
        strategy_id="sma_cross",
        data_by_timeframe={
            "15m": frame_15m,
            "1h": frame_1h,
            "4h": frame_4h,
            "1d": frame_1d,
        },
        base_config=StrategyRuntimeConfig(
            strategy_id="sma_cross",
            symbol="BTCUSDT",
            timeframe="1h",
            mode=RuntimeMode.BACKTEST,
            parameters={"fast_window": 5, "slow_window": 12, "quantity": 1.0},
        ),
        parameter_grid={
            "timeframe": ["15m", "1h", "4h", "1d"],
            "fast_window": [5, 8],
            "slow_window": [12, 20],
        },
        lookback_days=365,
        initial_cash=1000.0,
    )
    leaderboard = render_optimization_leaderboard(result, limit=5)

    assert result.best is not None
    assert result.best.timeframe in {"15m", "1h", "4h", "1d"}
    assert leaderboard.startswith("调参结果排行榜")
    assert "排名\t周期\t总收益%\t最大回撤%\t交易次数\t参数" in leaderboard

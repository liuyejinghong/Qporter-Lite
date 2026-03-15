from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from qporter_lite.backtest.engine import BacktestRunResult
from qporter_lite.backtest.metrics import BacktestSummary
from qporter_lite.core.models import StrategyRuntimeConfig


def build_report_payload(
    result: BacktestRunResult,
    summary: BacktestSummary,
    *,
    config: StrategyRuntimeConfig | None = None,
    narrative: str | None = None,
) -> dict[str, Any]:
    payload = {
        "summary": summary.to_dict(),
        "narrative": narrative or "",
        "fills": [
            {
                **asdict(fill),
                "side": fill.side.value,
                "order_type": fill.order_type.value,
                "timestamp": fill.timestamp.isoformat(),
            }
            for fill in result.fills
        ],
        "bars": [
            {
                **asdict(bar),
                "timestamp": str(bar.timestamp),
            }
            for bar in result.bar_results
        ],
    }
    if config is not None:
        payload["config"] = {
            "strategy_id": config.strategy_id,
            "symbol": config.symbol,
            "timeframe": config.timeframe,
            "mode": config.mode.value,
            "parameters": dict(config.parameters),
            "trade_management": dict(config.trade_management),
        }
    return payload


def render_backtest_summary_text(
    *,
    summary: BacktestSummary,
    bars_processed: int,
    evaluation_start: str,
    evaluation_end: str,
    warmup_bars: int,
    report_path: str | None = None,
) -> str:
    performance_text = _describe_performance(summary.total_return_pct, summary.max_drawdown_pct)
    lines = [
        "回测结果摘要",
        f"策略：{summary.strategy_id}",
        f"回测区间：{evaluation_start} 到 {evaluation_end}",
        f"K线数量：{bars_processed} 根",
        f"预热K线：{warmup_bars} 根",
        f"交易次数：{summary.trade_count} 次",
        f"总收益：{summary.total_return_pct:.4f}%",
        f"最大回撤：{summary.max_drawdown_pct:.4f}%",
        f"胜率：{summary.win_rate_pct:.2f}%",
        f"最终权益：{summary.final_equity:.4f}",
        f"已实现盈亏：{summary.realized_pnl:.4f}",
        f"手续费：{summary.fees_paid:.4f}",
        f"交易管理退出次数：{summary.trade_management_exit_count}",
        f"结果判断：{performance_text}",
    ]
    if summary.exit_reason_counts:
        lines.append(f"退出原因分布：{_render_exit_reason_counts(summary.exit_reason_counts)}")
    if report_path is not None:
        lines.append(f"报告文件：{report_path}")
    return "\n".join(lines)


def write_report(
    output_dir: Path,
    result: BacktestRunResult,
    summary: BacktestSummary,
    *,
    config: StrategyRuntimeConfig | None = None,
    narrative: str | None = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / f"{result.run_id}.json"
    payload = build_report_payload(result, summary, config=config, narrative=narrative)
    report_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if narrative is not None:
        summary_path = output_dir / f"{result.run_id}.summary.txt"
        summary_path.write_text(narrative, encoding="utf-8")
    return report_path


def _describe_performance(total_return_pct: float, max_drawdown_pct: float) -> str:
    if total_return_pct > 0 and max_drawdown_pct < 20:
        return "这次回测是盈利的，而且回撤还算可控。"
    if total_return_pct > 0:
        return "这次回测是盈利的，但回撤偏大，需要重点复查风险控制。"
    if total_return_pct > -5:
        return "这次回测整体接近打平，但没有形成稳定优势。"
    if total_return_pct > -20:
        return "这次回测明显亏损，策略参数或交易逻辑需要调整。"
    return "这次回测亏损很大，当前策略不适合直接投入下一阶段。"


def _render_exit_reason_counts(exit_reason_counts: dict[str, int]) -> str:
    ordered = sorted(exit_reason_counts.items())
    return ", ".join(f"{reason}={count}" for reason, count in ordered)

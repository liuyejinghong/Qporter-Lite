---
name: tuning-workflow
description: Use when a user asks to tune or optimize a strategy. This skill standardizes QPorter Lite tuning into a two-layer workflow, using either a discrete-search stack (`grid` / `random`) or an adaptive-search stack (`optuna`).
---

# Tuning Workflow

Use this skill when the user asks to:

- 调参
- 离散搜索调参
- 优化某个策略
- 自适应搜索调参
- Optuna 调参

The key rule is:

- both tuning modes use the same two-layer workflow
- the difference is only which optimization framework is used

## Terms

### 调参 / 离散搜索调参

Use the discrete-search optimization stack:

- `grid`
- `random`

### 自适应搜索调参 / Optuna 调参

Use the adaptive-search optimization stack:

- `optuna`

## Two-layer workflow

Never treat tuning as a single flat search by default.

Both tuning modes should follow these two layers:

1. Layer 1: coarse scan
2. Layer 2: focused refinement

### Layer 1: coarse scan

Goal:

- find promising timeframes
- find a rough parameter region
- eliminate obviously weak combinations quickly

Typical behavior:

- include timeframe in the search space
- scan the core strategy parameters only
- keep the search broad enough to compare `15m`, `1h`, `4h`, `1d`
- prefer short Chinese progress updates and readable ranking output

### Layer 2: focused refinement

Goal:

- narrow around the best combinations from layer 1
- spend more compute only where the first layer already showed signal

Typical behavior:

- keep only the best 1 to 2 timeframes from layer 1
- shrink the search space around the current best parameter region
- rerun with the selected framework
- report the final best timeframe, parameters, return, drawdown, and trade count

## Framework selection rule

The workflow shape stays the same. Only the optimization framework changes.

### If the user only says 调参 in a generic way

Do not assume they already understand the two search modes.

First give a short Chinese explanation:

- 离散搜索调参: clearer, easier to explain, good for bounded discrete spaces
- 自适应搜索调参: better for larger or more complex spaces, more efficient at focusing on promising regions

Then give a practical recommendation based on the current task.

Default recommendation:

- if the strategy is still in the first validation pass or the search space is small, recommend 离散搜索调参
- if the user already knows the strategy roughly works and wants stronger refinement, recommend 自适应搜索调参

Keep this explanation brief. The goal is to reduce confusion, not to turn it into a tutorial.

### If the user says 调参 / 离散搜索调参

Use the discrete-search stack:

- layer 1: `random` or `grid`
- layer 2: `grid` or `random` again, but on a narrower space

Default preference:

- if the space is small and discrete, prefer `grid`
- if the space is wider, prefer `random`

### If the user says 自适应搜索调参 / Optuna 调参

Use the adaptive-search stack:

- layer 1: `optuna`
- layer 2: `optuna` again, but with a narrowed search region and a larger trial budget if needed

Prefer the bundled script:

- `scripts/deep_tune.py`

Run it with a short command such as:

- `PYTHONPATH=src python3 skills/tuning-workflow/scripts/deep_tune.py sma_cross`

Do not collapse deep tuning into one tiny Optuna demo run unless the user explicitly asks for a quick demo.

## Reporting rule

During tuning, do not assume the user can reliably see live progress in Codex.

Before the run starts, tell the user:

- planned trial count or search size
- the rough search scope
- the expected waiting time in minutes when it is material

After each layer, report in Chinese:

- 本层目标
- 本层搜索范围
- 当前最优周期
- 当前最优参数
- 当前最优总收益
- 当前最优最大回撤

After the full tuning workflow, summarize:

- whether the strategy improved
- whether the best timeframe changed
- whether the strategy is worth further iteration

Do not paste the raw execution script or large shell command body back to the user unless they explicitly ask for it.

Do not run user-visible heredoc commands for deep tuning if a bundled script can do the job. Keep the surfaced terminal command short and readable.

The user should normally see:

- estimated work size
- estimated waiting time
- search scope
- result tables
- diagnosis
- actionable suggestions

## Post-run diagnosis rule

After every tuning run, provide a Chinese diagnosis in human terms.

The diagnosis should go beyond raw numbers and explain:

- 这个策略目前算不算好
- 好在哪里
- 不好在哪里
- 当前最主要的问题更像是信号、退出、止损、周期错配，还是参数空间太窄

Use metric-driven interpretation, for example:

- if return is weak but drawdown is controlled, explain it may be stable but lacking edge
- if return is negative and trade count is very high, explain the signal is likely noisy or over-trading
- if drawdown is large, discuss stop-loss, exit logic, or trend filter weakness
- if high timeframes are consistently better, explain the strategy is likely more suitable for trend capture than low-timeframe noise
- if tuning only narrows losses but does not turn profitable, explain the structure may be weak and logic changes are likely needed

## Suggestion rule

After diagnosis, always provide constructive next steps.

Suggestions should be specific, such as:

- expand the search space around the winning region
- add trend filters
- improve exit logic
- add stop-loss / take-profit constraints
- reduce signal frequency
- introduce volatility filters
- stop further tuning and revise the strategy structure first

## Guardrails

- do not pretend a tiny search budget is a final conclusion
- do not report only the final winner without showing the search scope
- do not mix standard and deep tuning semantics in the same run unless the user asks
- if `optuna` is not installed, say so clearly and do not fake the deep tuning path

## Suggested defaults

If the user does not specify details:

- symbol: `BTCUSDT`
- timeframes: `15m,1h,4h,1d`
- backtest window: most recent `365` days

For discrete-search tuning:

- layer 1: broad but moderate search
- layer 2: narrowed search around the top region

For adaptive-search tuning:

- layer 1: meaningful Optuna trial budget, not a toy run
- layer 2: refined Optuna search around the top region

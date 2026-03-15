# Strategy Authoring

Strategies live in `src/qporter_lite/strategy/` and matching YAML config files live in `config/strategies/`.

Rules:

- One strategy per Python file
- Strategy code reads market data and emits signals plus order intents
- Strategy code does not call exchange APIs directly
- New strategies should inherit `StrategyBase`
- New strategy files should implement `configure()`, set `warmup_bars`, and attach explicit `signal_reason` / `signal_metadata`

## Recommended authoring workflow

1. Put a natural-language or semi-structured strategy description under `inputs/strategy_specs/`
2. Generate a strategy YAML file under `config/strategies/`
3. Generate the matching Python strategy file under `src/qporter_lite/strategy/`
4. Sync or reuse local Binance USD-M data
5. Run a backtest first
6. If results are weak, run optimization across parameters and timeframes

Recommended bootstrap command:

- `qporter strategy scaffold <strategy_id>`

The scaffold now generates:

- a draft YAML with `recommended_timeframes`, starter `signal_window`, and separated trade-management defaults
- a Python strategy file with `configure()`, `warmup_bars`, signal metadata, and a minimal market-order path
- CLI next-step hints for `strategy show` and the first backtest command

## Example input spec

See:

- `inputs/strategy_specs/sma_cross_4h_trend_following.md`

## Strategy normalization skill

This repository also includes a project-level skill for converting messy natural-language strategy requests into a normalized spec:

- `skills/strategy-spec-normalizer/SKILL.md`
- `skills/tuning-workflow/SKILL.md`

Use it when the user gives incomplete notes or loose natural language and you want a stable intermediate file before generating YAML and Python.

The skill should first do a short Socratic clarification pass, then normalize the request into a spec. If the user is unsure, it should propose a few concrete defaults instead of inventing hidden assumptions.

If the user asks for tuning, use the tuning workflow skill. The project semantics are:

- `调参` / `离散搜索调参`: use the discrete-search stack (`grid` / `random`)
- `自适应搜索调参` / `Optuna 调参`: use the adaptive-search stack (`optuna`)

Both tuning modes should still follow the same two-layer workflow:

1. broad coarse scan across timeframe and core parameters
2. focused refinement around the best region

## What the spec should contain

- target market and symbol
- preferred execution timeframes
- entry and exit logic
- default parameters
- default trade management controls
- risk constraints
- validation expectations

## What the agent should produce

- one strategy YAML file
- one Python strategy implementation
- a short explanation of the chosen default timeframe
- a Chinese backtest summary
- if requested, a Chinese optimization summary

## Config split

For new strategies, keep config responsibilities separate:

- `parameters`: strategy-specific signal and indicator settings
- `trade_management`: shared controls such as `stop_loss_pct`, `take_profit_pct`, `trailing_stop_pct`, `max_holding_bars`, `cooldown_bars`, and `confirm_bars`

When defining optimization spaces:

- put signal logic in `optimize.parameter_space`
- put shared trade lifecycle controls in `optimize.trade_management_parameter_space`

## Scaffold defaults

The generated scaffold intentionally includes a minimal but runnable baseline:

- `parameters.quantity`
- `parameters.signal_window`
- `recommended_timeframes: [1h, 4h]`
- starter `optimize.parameter_space.signal_window`
- starter `optimize.trade_management_parameter_space.confirm_bars`

Treat these as placeholders to be refined from the actual strategy spec, not as production-ready alpha.

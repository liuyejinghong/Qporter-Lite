---
name: strategy-spec-normalizer
description: Use when a user describes a trading strategy in messy or partial natural language and you need to normalize it into a concise strategy spec file for QPorter Lite before generating YAML/Python strategy files.
---

# Strategy Spec Normalizer

Turn loose natural-language strategy ideas into a standard spec file under `inputs/strategy_specs/`.

## When to use

Use this skill when:

- the user gives an incomplete or messy strategy description
- the user pastes bullet points, notes, or a chat transcript about a strategy
- you want to reduce token usage before generating strategy code
- you need a stable intermediate document before backtest or optimize work

Do not use this skill if the user already provided a clean spec file in `inputs/strategy_specs/`.

## Output target

Write a normalized spec to:

- `inputs/strategy_specs/<strategy_id>.md`

Use the template in:

- `assets/strategy_spec_template.md`

## Required normalization steps

1. Extract the strategy intent in plain English
2. Before writing the spec, run a short Socratic clarification pass when important details are missing
3. Infer or preserve:
   - symbol
   - preferred timeframes
   - entry logic
   - exit logic
   - default parameters
   - constraints
   - validation workflow
4. Mark assumptions explicitly instead of hiding them
5. Keep the spec concise and implementation-ready
6. Do not generate exchange adapter logic or execution details in the spec

## Socratic clarification pass

When the user description is incomplete, ask a small number of targeted questions before normalizing the spec.

The goal is not to interrogate the user endlessly. The goal is to resolve the highest-impact ambiguities first.

Prioritize these topics:

1. market and symbol
2. timeframe preference
3. entry trigger
4. exit trigger
5. risk limits
6. parameters the user explicitly cares about

Good question style:

- short
- concrete
- contrastive when possible
- focused on one decision at a time

Examples:

- "你更偏向做趋势跟随，还是做均值回归？"
- "这个策略你想先跑哪个周期，15m、1h、4h 还是 1d？"
- "开仓后是等反向信号平仓，还是要固定止损止盈？"
- "你最在意调哪些参数，窗口长度、阈值，还是止损止盈比例？"

## Suggestion mode

If the user is unsure, propose a small number of concrete defaults instead of asking open-ended questions forever.

Suggestions should be framed as options, not hidden decisions.

Examples:

- "如果你暂时不确定，我建议先从 1h 和 4h 开始，而不是 15m。"
- "如果你还没想好退出逻辑，可以先用反向信号平仓，后面再加止损止盈。"
- "如果你只是想先验证方向，可以先只调 2 到 3 个核心参数。"

## Decision rule

Use this sequence:

1. ask only the minimum high-impact questions
2. if the user is unsure, offer 2 to 3 concrete suggestions
3. capture the user's choice
4. write the normalized spec
5. label any remaining assumptions explicitly

## If information is missing

Prefer explicit placeholders over invented precision.

Examples:

- `TBD`
- `Assumption: preferred timeframe starts with 1h and 4h`
- `Assumption: quantity uses the project default`
- `User undecided: start with reverse-signal exit and revisit after first backtest`

## After normalization

Once the spec file exists, continue with the project workflow:

1. generate `config/strategies/<strategy_id>.yaml`
2. generate `src/qporter_lite/strategy/<strategy_id>.py`
3. run backtest
4. if weak, run optimize across timeframe and parameters

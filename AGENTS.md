# AGENTS.md

## Project intent

QPorter Lite is an AI-agent-friendly trading scaffold. Follow the development document in the repository root as the primary product spec.

## Working rules

- Keep the execution path fixed: `backtest -> testnet -> live`.
- Do not add internal natural-language strategy parsing.
- Keep exchange-specific fields isolated to execution adapters.
- Make all CLI output explicit and operator-readable.
- Generate a `run_id` for every meaningful run path.

## Strategy generation path

When a user describes a strategy in natural language, generate:

- `config/strategies/<strategy_id>.yaml`
- `src/qporter_lite/strategy/<strategy_id>.py`

Then validate with backtest first before any testnet or live path.

If the user places a strategy description under `inputs/strategy_specs/`, prefer using that file as the source input.

Recommended validation flow:

1. Read the strategy spec
2. Generate the YAML and Python strategy files
3. Run local backtests on recommended timeframes
4. If results are weak, run optimization across timeframe and strategy parameters
5. Only after local validation, discuss testnet or live execution

## Dependency awareness

Base local workflow uses:

- `pip install -e .`

Advanced optimization with Optuna uses:

- `pip install -e '.[optimize]'`

Before attempting `--method optuna`, check whether `optuna` is installed. If it is missing, tell the user clearly and avoid pretending the path is runnable.

## Project-local skill

The repository includes project-local skills:

- `skills/strategy-spec-normalizer/SKILL.md`
- `skills/tuning-workflow/SKILL.md`

Use it when a user provides a messy natural-language strategy description and you want to normalize it into `inputs/strategy_specs/<strategy_id>.md` before generating code.

When using this skill:

1. ask a small number of high-impact clarification questions
2. if the user is unsure, offer concrete suggestions
3. only then write the normalized spec
4. record remaining assumptions explicitly in the spec

Use the tuning workflow skill when the user asks to tune a strategy.

Tuning semantics are fixed:

- `调参` or `离散搜索调参` means the discrete-search stack (`grid` / `random`)
- `自适应搜索调参` or `Optuna 调参` means the adaptive-search stack (`optuna`)

Avoid framing the distinction as "浅" versus "深". The real distinction is search method:

- discrete-search: explicit combinations or sampling over a bounded discrete space
- adaptive-search: trial allocation that adapts based on previous results

If the user only says `调参` in a generic sense, do not assume they know the distinction already.

Briefly explain both search modes in Chinese and give a practical recommendation before running.

Both must follow the same two-layer workflow:

1. first do a broad coarse scan across timeframe + core parameters
2. then do a focused refinement around the best region

The difference is only the optimization framework used in each layer.

When reporting tuning work:

- do not paste the raw execution script or long shell body unless the user explicitly asks for it
- prefer short script-based commands over heredoc commands for user-visible tuning runs
- do not rely on live progress visibility in Codex; tell the user the planned trial count/search size and expected wait time before the run
- always include a Chinese diagnosis after the run
- the diagnosis should explain whether the strategy is good, where it is strong, where it is weak, and what the likely bottleneck is
- always end with constructive next-step suggestions instead of only listing metrics

# QPorter Lite Handoff

This file is the short handoff for restarting a Codex session.

## Current status

- Main development-document scope: complete
- Local workflow status: usable
- Test status: `135+ passed`
- Current phase: live execution path complete

## What is working

- Local Binance USD-M data sync and catalog
- Local data validation with gap warnings and catalog summary output
- Local backtest with Chinese summary output
- Discrete-search tuning:
  - `grid`
  - `random`
- Adaptive-search tuning:
  - `optuna`
- Two-layer tuning workflow:
  1. coarse scan
  2. focused refinement
- Binance Live execution path:
  - `exec live`, `exec live-loop`, `exec serve-live`
  - 5 safety gates (read-only, confirm-live, emergency-stop, daily-loss, reconcile)
  - Docker-ready live runner service
- Project-local skills for:
  - strategy spec normalization
  - tuning workflow

## Important tuning semantics

Do not frame tuning modes as "shallow" versus "deep".

- `调参` / `离散搜索调参`
  - search method: discrete search
  - framework: `grid` / `random`
- `自适应搜索调参` / `Optuna 调参`
  - search method: adaptive search
  - framework: `optuna`

If the user only says `调参`, first briefly explain both search modes and give a practical recommendation.

## Important reporting rules

- Do not paste large heredoc command bodies or raw execution scripts unless explicitly requested
- In Codex, do not rely on live progress visibility
- Before tuning runs, tell the user:
  - planned trial count or search size
  - rough search scope
  - rough waiting time
- After tuning runs, always include:
  - result
  - diagnosis
  - conclusion
  - actionable suggestions

## Current config structure

Strategy configs now separate:

- `parameters`
  - strategy-specific signal parameters
- `trade_management`
  - generic trade lifecycle controls

Optimization configs now separate:

- `optimize.parameter_space`
  - strategy-specific search dimensions
- `optimize.trade_management_parameter_space`
  - generic reusable search dimensions

## Current module shape

- `config`
  - strategy, trade-management, and optimize config validation is standardized
- `backtest`
  - generic trade-management supports `stop_loss_pct`, `take_profit_pct`, `trailing_stop_pct`, `max_holding_bars`, `cooldown_bars`, `confirm_bars`
- `optimize`
  - discrete-search and adaptive-search flows both support layered artifacts and Chinese diagnosis
- `execution`
  - `client -> adapter -> executor` boundary exists with env/file/static/remote clients, `QPORTER_TESTNET_REMOTE=1` switches to a real Binance Testnet REST read client, the same client can now submit signed testnet orders, the CLI exposes `exec testnet`, `exec testnet-loop`, `exec serve-testnet`, `exec order`, `exec cancel`, and `exec flatten`, non-dry-run manual orders require clean reconcile state plus remote mode, active divergence degrades execution health, and automated duplicate signals are suppressed.
  - Binance Live execution is now complete with `exec live`, `exec live-loop`, and `exec serve-live`. It enforces 5 safety gates (read-only, confirm-live, emergency-stop, daily-loss, reconcile) and requires `QPORTER_LIVE_REMOTE=1` for real API calls.
- `strategy`
  - scaffold and template now include stronger authoring defaults and next-step guidance
- `data`
  - validation now surfaces timestamp-gap warnings and catalog summary output
- `cli`
  - `qporter report latest/show` can inspect stored backtest and optimize artifacts by kind, run id, or file path
- `ops/services`
  - `doctor` and `onboard` now surface execution-state presence, divergence count, latest backtest artifact, and current testnet snapshot mode; looped testnet automation can emit Telegram notifications when blocked, and a dedicated Telegram gateway can now accept commands from one authorized chat

## Next recommended work

The next module to deepen is:

- `ops/services`
  - if continuing, the remaining high-value step is broader command coverage and stronger approval policy for Telegram-triggered trading actions.
- `strategy`
  - add more complex strategies (e.g., multi-symbol, multi-timeframe).
- `execution`
  - add more exchange adapters (e.g., OKX, Bybit).

## Skills to load mentally

Project-local skills:

- `skills/strategy-spec-normalizer/SKILL.md`
- `skills/tuning-workflow/SKILL.md`

Key repo docs:

- `TASKS.md`
- `AGENTS.md`
- `docs/architecture.md`
- `docs/quickstart.md`
- `docs/strategy_authoring.md`

## Suggested restart prompt

If restarting a conversation, ask Codex to read:

1. `HANDOFF.md`
2. `TASKS.md`
3. `AGENTS.md`

Then continue from `T058`.

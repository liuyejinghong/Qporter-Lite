# QPorter Lite Task Board

This file is the working task board for the repository. Update it whenever scope, status, or priority changes.

## Labels

Priority scale:

- `P0`: blocks the core runnable path
- `P1`: core product capability
- `P2`: operational completeness
- `P3`: polish and extended support

Task types:

- `bootstrap`: project skeleton and packaging
- `core`: shared models, enums, config, runtime contracts
- `data`: market data sync, catalog, validation, resample
- `strategy`: strategy interface, built-ins, registry
- `backtest`: simulation, metrics, reports
- `optimize`: parameter search and ranking
- `execution`: testnet/live execution and safety controls
- `ops`: logging, audit, notifier, doctor, onboard
- `docs`: operator and agent-facing documentation
- `test`: automated verification

Status values:

- `done`
- `in_progress`
- `todo`
- `blocked`

## Snapshot

Current focus:
- none currently assigned

Progress summary:

- `P0`: 7 done, 0 in progress, 0 todo
- `P1`: 17 done, 0 in progress, 0 todo
- `P2`: 7 done, 0 in progress, 0 todo
- `P3`: 25 done, 0 in progress, 0 todo

## P0

| ID | Type | Status | Task | Notes |
| --- | --- | --- | --- | --- |
| T001 | bootstrap | done | Create repository skeleton and package entrypoint | `pyproject.toml`, package layout, docs/config directories created |
| T002 | core | done | Define initial enums, dataclasses, and run_id helper | Minimal runtime contracts are in place |
| T003 | core | done | Add layered YAML config loader and resolver | Supports base + env + strategy merge |
| T004 | strategy | done | Add `StrategyBase`, template strategy, and two built-in strategies | `sma_cross`, `donchian_breakout` |
| T005 | strategy | done | Add minimal strategy registry scan and CLI read path | `strategy list/show` works |
| T006 | docs | done | Add baseline project docs and `.env.example` | Includes `README`, `AGENTS`, quickstart, strategy authoring, live safety |
| T007 | test | done | Add initial smoke tests for config and registry | `pytest` passing |

## P1

| ID | Type | Status | Task | Notes |
| --- | --- | --- | --- | --- |
| T008 | strategy | done | Complete strategy management CLI | Added `strategy scaffold` and `strategy archive` with tests, stronger scaffold defaults, and clearer operator next-step guidance |
| T009 | strategy | done | Add richer strategy manifest metadata | Added timestamps, tags, source type, status, and richer CLI display |
| T010 | backtest | done | Implement minimal broker simulator | Added market/limit/stop handling, position accounting, and tests |
| T011 | backtest | done | Implement backtest engine | Added run result and per-bar trace over strategy + broker execution |
| T012 | backtest | done | Add backtest metrics and report outputs | Added summary metrics and JSON report output with tests |
| T013 | optimize | done | Implement grid search runner | Added parameter grid expansion, ranking, best-trial selection, and timeframe-aware optimization runner |
| T014 | optimize | done | Implement random search runner and leaderboard output | Added seeded sampling and leaderboard text output |
| T015 | ops | done | Add structured logging and audit writer | Added reusable JSONL log and audit writers with standard event fields |
| T016 | ops | done | Expand `qporter doctor` checks | Added env, config, strategy registry, directories, and local backtest smoke checks |
| T017 | ops | done | Expand `qporter onboard` guidance | Added missing-input summary and next-step command guidance |
| T018 | execution | done | Add execution mode contracts and Binance adapter boundary | Added unified execution models, mode policies, and Binance adapter normalization |
| T019 | execution | done | Implement Binance Testnet execution path | Added local testnet executor with credential checks, read-only gating, client-based snapshot ingestion, and remote-client integration boundary |
| T020 | execution | done | Implement live safety gates | Added reusable live safety guard for confirmation, read-only, emergency stop, and daily loss breaker |
| T054 | execution | done | Implement Binance Live executor with 5 safety gates | Added `BinanceLiveExecutor` with read-only, confirm-live, emergency-stop, daily-loss, and reconcile gates |
| T055 | execution | done | Add `qporter exec live`, `live-loop`, and `serve-live` commands | Added one-shot, bounded loop, and long-running live service runners |
| T056 | execution | done | Add Docker-ready live runner service | Added `qporter-live` service to `docker-compose.yml` and `live_runner` mode to `entrypoint.sh` |
| T057 | docs | done | Update documentation for the new live execution path | Updated `live_safety.md`, `operator_promotion_runbook.md`, `architecture.md`, `HANDOFF.md`, and `TASKS.md` |

## P2

| ID | Type | Status | Task | Notes |
| --- | --- | --- | --- | --- |
| T021 | execution | done | Implement `qporter exec stop`, `reconcile`, `status`, `healthcheck` | Added local execution state store plus normalized testnet status/healthcheck/reconcile CLI flows |
| T022 | ops | done | Add Telegram notifier service | Added config validation and dry-run payload builder for Telegram alerts |
| T023 | data | done | Implement market data sync and catalog | Added Binance Futures BTCUSDT sync, 3-year local CSV cache, local catalog, and catalog summary visibility in the CLI |
| T024 | data | done | Add resample and validation utilities | Added OHLCV validation, resampling, CLI validation with timestamp-gap warnings, 1-year default backtest window, and strategy warmup handling |
| T025 | docs | done | Add architecture and logging spec docs | Added architecture, logging spec, and updated quickstart for the real local workflow |
| T026 | test | done | Add unit coverage for strategy logic, CLI, and config | Extended tests to cover strategy config wiring, data utilities, and output formatting |
| T027 | test | done | Add integration tests for backtest and strategy registry workflows | Added local workflow integration tests for data, backtest, report, and optimize paths |

## P3

| ID | Type | Status | Task | Notes |
| --- | --- | --- | --- | --- |
| T028 | optimize | done | Add optional Optuna runner | Added optional Optuna-based search path with clean CLI fallback when the dependency is missing |
| T029 | docs | done | Add example strategy input workflow under `inputs/strategy_specs/` | Added concrete strategy spec example and linked the authoring workflow in docs and AGENTS |
| T030 | docs | done | Add project skill for natural-language strategy normalization | Added a project-local skill and template for converting messy user requests into normalized strategy specs |
| T031 | ops | done | Add non-TTY progress bar fallback for Codex and log-captured runs | Unified progress reporting so TTY uses `tqdm` and non-TTY prints readable progress bars with percent and ETA |
| T032 | docs | done | Standardize two-layer tuning semantics for standard vs deep optimization | Added a project-local tuning skill and documented that both tuning modes use the same two-layer workflow with different search frameworks |
| T033 | docs | done | Standardize tuning result reporting and diagnosis | Added rules that tuning runs should not dump raw execution scripts and must end with Chinese diagnosis plus actionable suggestions |
| T034 | docs | done | Replace visible heredoc tuning runs with short script entrypoints | Added bundled deep-tuning script and updated skill guidance to keep surfaced terminal commands concise |
| T035 | docs | done | Standardize Codex tuning updates around workload estimates | Updated tuning guidance so Codex runs should report planned trial count/search size and expected wait time instead of assuming live progress is visible |
| T036 | docs | done | Rename tuning modes around actual search behavior | Replaced misleading "standard/deep" labels with "discrete-search" and "adaptive-search" terminology across skills and docs |
| T037 | docs | done | Add generic tuning-mode explanation step for users | Updated tuning skill and AGENTS so generic "调参" requests first get a short explanation of both search modes plus a practical recommendation |
| T038 | core | done | Add generic trade-management schema to runtime config and optimization inputs | Added `trade_management` to runtime config, split optimize schema into strategy and trade-management spaces, and updated strategy templates/docs |
| T039 | backtest | done | Add first reusable trade-management exits to the backtest engine | Backtest now supports generic `stop_loss_pct`, `take_profit_pct`, and `max_holding_bars`, and both search modes can optimize them |
| T040 | backtest | done | Expand generic trade-management support beyond first batch | Added generic `trailing_stop_pct`, `cooldown_bars`, and `confirm_bars` support in backtest plus parameter-aware layer-2 narrowing for the new trade-management fields |
| T041 | ops | done | Add artifact/report consumption CLI surface | Added `qporter report latest/show` so operators can inspect stored backtest and optimize artifacts by kind, run id, or file path |
| T042 | execution | done | Add real Binance Testnet read client behind execution client boundary | Added a signed REST read client for account, position-risk, and open-order snapshots, plus env-based default client switching via `QPORTER_TESTNET_REMOTE=1` |
| T043 | execution | done | Extend testnet remote client to signed order submission and richer reconcile state | Added market/limit/stop-style testnet order submission behind the same execution client boundary and persisted richer account/order/position details during reconcile |
| T044 | execution | done | Expose operator cancel/flatten actions on the execution CLI surface | Added `qporter exec cancel` and `qporter exec flatten` with dry-run support over the shared testnet executor path |
| T045 | execution | done | Add manual operator order command and explicit reconcile divergence output | Added `qporter exec order` with dry-run-by-default semantics and upgraded reconcile to report local-vs-remote divergence lines |
| T046 | ops | done | Surface execution-state and divergence visibility in doctor/onboard | Added execution-state checks, latest backtest artifact visibility, testnet snapshot mode, and divergence count/operator guidance to `doctor` and `onboard` |
| T047 | execution | done | Add safety gates for non-dry-run manual orders | Manual `exec order --no-dry-run` now requires remote mode, a prior reconcile, zero active divergences, and no emergency stop |
| T048 | execution | done | Propagate reconcile divergence into explicit degraded execution state | Added `reconcile_status`, divergence count persistence, and degraded healthcheck behavior when reconcile divergence remains active |
| T049 | execution | done | Add one-shot automated strategy execution path for Binance Testnet | Added `qporter exec testnet <strategy_id>` to load recent local market data, evaluate a strategy once, submit intents through the testnet executor, and persist run artifacts plus audit logs |
| T050 | execution | done | Add bounded loop runner and duplicate-signal suppression for automated testnet runs | Added `qporter exec testnet-loop`, persisted simple signal fingerprints in execution state, and blocked repeat submissions on unchanged signals |
| T051 | ops | done | Add loop-level artifact and notification hook for automated testnet runs | Added aggregate `testnet_loop` run artifacts and optional notifier payload emission when blocked loop runs occur |
| T052 | execution | done | Add long-running testnet service runner for VPS-style deployment | Added `qporter exec serve-testnet` so the process can stay alive, refresh market data, and only execute when a new bar appears |
| T053 | ops | done | Add Telegram command gateway for remote operator control | Added `qporter telegram serve`, long-poll update handling, authorized chat gating, safe command routing, and Docker deployment as a second service |

## Update rules

- When work starts, switch the task to `in_progress`.
- When behavior is implemented and minimally verified, switch the task to `done`.
- If a task splits, keep the original ID and add follow-up IDs below it.
- If scope changes, update the Notes column instead of silently changing the task title.

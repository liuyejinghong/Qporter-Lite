# QPorter Lite

QPorter Lite is a lightweight strategy framework for Binance USD-M futures with a fixed path:

1. Local backtest
2. Binance Testnet automated execution
3. Binance Live automated execution

This repository currently contains the initial runnable skeleton aligned with the development document.

## Quick start

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
qporter status
qporter strategy list
qporter doctor
```

## Dependencies

Base workflow uses:

```bash
pip install -e .
```

Advanced optimization with Optuna uses the optional dependency group:

```bash
pip install -e '.[optimize]'
```

If `optuna` is not installed, `qporter optimize run <strategy> --method optuna` will stop with a clear message instead of running.

Tuning semantics:

- `调参` / `离散搜索调参`: discrete-search stack (`grid` / `random`)
- `自适应搜索调参` / `Optuna 调参`: adaptive-search stack (`optuna`)
- both use the same two-layer workflow: coarse scan first, then focused refinement

The naming is intentional: the distinction is search method, not "shallow" versus "deep."

Strategy configs now separate:

- `parameters`: strategy-specific signal logic
- `trade_management`: shared controls such as stop loss, take profit, trailing stop, cooldown bars, confirm bars, and max holding bars

## Layout

- `src/qporter_lite/`: application package
- `config/`: layered YAML configuration
- `docs/`: operator and authoring documentation
- `artifacts/`: generated outputs
- `logs/`: structured logs by category

See [docs/quickstart.md](docs/quickstart.md) for the intended setup flow.
See [docs/operator_promotion_runbook.md](docs/operator_promotion_runbook.md) for the operator path from backtest to testnet to live-readiness.
See [docs/telegram_approval_policy.md](docs/telegram_approval_policy.md) for the Telegram command approval boundary and current enforcement expectations.
See [docs/architecture.md](docs/architecture.md) for the current module layout.
See [docs/logging_spec.md](docs/logging_spec.md) for the structured logging contract.
See [HANDOFF.md](HANDOFF.md) for the short restart handoff when opening a new Codex conversation.

Progress is tracked in [TASKS.md](TASKS.md).

# Deployment

## Docker services

The intended VPS deployment shape is two long-running Docker containers.

Default service entrypoints:

```bash
python3 -m qporter_lite.cli exec serve-testnet <strategy_id>
python3 -m qporter_lite.cli telegram serve
```

The provided Docker setup wraps both commands through `docker/entrypoint.sh`.

## Required environment variables

At minimum:

- `BINANCE_TESTNET_API_KEY`
- `BINANCE_TESTNET_API_SECRET`

Recommended:

- `QPORTER_TESTNET_REMOTE=1`
- `QPORTER_ALLOW_INSECURE_SSL=1`
- `STRATEGY_ID=sma_cross`
- `SYMBOL=BTCUSDT`
- `TIMEFRAME=1h`
- `POLL_SECONDS=30`
- `DRY_RUN=1` for first deployment verification
- `TELEGRAM_BOT_TOKEN=<token>`
- `TELEGRAM_CHAT_ID=<chat_id>`

Optional:

- `NOTIFY=1`
- `MAX_CYCLES=<n>` for bounded smoke runs
- `TELEGRAM_POLL_SECONDS=5`
- `TELEGRAM_FETCH_TIMEOUT=20`

## Start

```bash
docker compose up -d --build
```

## Logs

Container stdout:

```bash
docker compose logs -f
```

Structured files:

- `logs/execution/execution.jsonl`
- `logs/audit/audit.jsonl`
- `logs/telegram/telegram.jsonl`

Artifacts:

- `artifacts/runs/`

## First deployment recommendation

1. Deploy with `DRY_RUN=1`
2. Verify container health and logs
3. Run `docker compose exec qporter-testnet python3 -m qporter_lite.cli exec status --symbol BTCUSDT`
4. Run `docker compose exec qporter-testnet python3 -m qporter_lite.cli exec reconcile --symbol BTCUSDT`
5. Run `docker compose exec qporter-testnet python3 -m qporter_lite.cli status` and confirm:
   - `testnet_service_health` is not `unknown` after the service has started
   - `telegram_gateway_health` is not `unknown` after the gateway has started
   - stale or degraded values are investigated before moving past dry-run
6. Switch to `DRY_RUN=0` only after reconcile is clean
7. Verify the Telegram gateway replies to `/ping`

#!/bin/sh
set -eu

STRATEGY_ID="${STRATEGY_ID:-sma_cross}"
SYMBOL="${SYMBOL:-BTCUSDT}"
TIMEFRAME="${TIMEFRAME:-1h}"
LOOKBACK_BARS="${LOOKBACK_BARS:-300}"
POLL_SECONDS="${POLL_SECONDS:-30}"
MAX_CYCLES="${MAX_CYCLES:-}"
NOTIFY="${NOTIFY:-0}"
DRY_RUN="${DRY_RUN:-1}"
FETCH_TIMEOUT="${FETCH_TIMEOUT:-20}"
CONFIRM_LIVE="${CONFIRM_LIVE:-0}"
MAX_DAILY_LOSS_PCT="${MAX_DAILY_LOSS_PCT:-0.05}"
QPORTER_SERVICE_MODE="${QPORTER_SERVICE_MODE:-testnet_runner}"

mkdir -p /app/data /app/logs /app/state /app/artifacts

if [ "${QPORTER_SERVICE_MODE}" = "telegram_gateway" ]; then
  set -- python3 -m qporter_lite.cli telegram serve \
    --poll-seconds "${POLL_SECONDS}" \
    --fetch-timeout "${FETCH_TIMEOUT}"
elif [ "${QPORTER_SERVICE_MODE}" = "live_runner" ]; then
  set -- python3 -m qporter_lite.cli exec serve-live "${STRATEGY_ID}" \
    --symbol "${SYMBOL}" \
    --timeframe "${TIMEFRAME}" \
    --lookback-bars "${LOOKBACK_BARS}" \
    --poll-seconds "${POLL_SECONDS}" \
    --max-daily-loss-pct "${MAX_DAILY_LOSS_PCT}"

  if [ "${NOTIFY}" = "1" ] || [ "${NOTIFY}" = "true" ]; then
    set -- "$@" --notify
  fi

  if [ "${CONFIRM_LIVE}" = "1" ] || [ "${CONFIRM_LIVE}" = "true" ]; then
    set -- "$@" --confirm-live
  fi
else
  set -- python3 -m qporter_lite.cli exec serve-testnet "${STRATEGY_ID}" \
    --symbol "${SYMBOL}" \
    --timeframe "${TIMEFRAME}" \
    --lookback-bars "${LOOKBACK_BARS}" \
    --poll-seconds "${POLL_SECONDS}"

  if [ "${NOTIFY}" = "1" ] || [ "${NOTIFY}" = "true" ]; then
    set -- "$@" --notify
  fi

  if [ "${DRY_RUN}" = "0" ] || [ "${DRY_RUN}" = "false" ]; then
    set -- "$@" --no-dry-run
  fi
fi

if [ -n "${MAX_CYCLES}" ]; then
  set -- "$@" --max-cycles "${MAX_CYCLES}"
fi

exec "$@"

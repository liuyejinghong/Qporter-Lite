# OpenClaw Integration Notes

Date: 2026-03-09

## Discussion goal

Capture the current architecture discussion about combining OpenClaw with QPorter Lite before writing a formal implementation spec.

## Current working view

OpenClaw should be treated as the operator-facing gateway and channel layer, not as the trading core itself.

Recommended split:

1. `QPorter core`
   - strategy
   - data
   - backtest
   - optimize
   - execution
   - risk and safety state

2. `QPorter control surface`
   - explicit typed operator actions
   - status, healthcheck, reconcile
   - report lookup
   - emergency stop
   - selected trading actions

3. `OpenClaw gateway`
   - Telegram / WhatsApp / Discord / Web UI entry
   - session routing
   - multi-channel agent access
   - agent memory / tools / gateway auth

4. `OpenClaw agent/tool layer`
   - invokes QPorter through a narrow interface
   - should not directly own exchange logic

## Architectural recommendation

Do not embed OpenClaw deeply into the QPorter execution path.

Prefer:

- OpenClaw as the outer gateway
- QPorter as the inner trading engine
- a narrow typed bridge between them

Avoid:

- letting OpenClaw directly manipulate exchange adapters
- mixing OpenClaw session logic into backtest/testnet/live internals
- letting natural-language requests bypass QPorter safety gates

## Why this shape is preferred

1. It preserves the existing fixed path:
   - `backtest -> testnet -> live`

2. It keeps exchange-specific concerns isolated in QPorter execution adapters.

3. It allows OpenClaw to evolve independently as a gateway/channel system.

4. It reduces blast radius:
   - if OpenClaw session/channel logic breaks, trading core remains structurally separate

5. It makes safety policy easier:
   - QPorter remains the final decision point for trading actions

## Practical target shape

If OpenClaw is integrated later, the likely long-term shape should be:

- OpenClaw receives operator messages
- OpenClaw routes them to a QPorter tool or command bridge
- QPorter executes only approved typed actions
- QPorter returns explicit operator-readable responses
- OpenClaw sends the result back to the channel

## Likely bridge forms

Possible bridge options discussed:

1. CLI bridge
   - OpenClaw calls `qporter ...`
   - easiest to ship
   - weaker typed contract

2. Local HTTP / RPC control API
   - OpenClaw calls typed QPorter endpoints
   - better long-term boundary
   - better for auth, audit, structured results

3. Direct library embedding
   - OpenClaw imports QPorter Python modules directly
   - fastest in-process path
   - weakest isolation
   - currently not preferred

## Current recommendation

Best likely direction:

- short term: keep the current Telegram gateway usable
- medium term: replace or front it with OpenClaw
- long term: expose a typed QPorter operator API for OpenClaw tools to call

## What OpenClaw should control

Safe early scope:

- status
- doctor
- onboard
- latest reports
- strategy inspection
- exec status
- exec healthcheck
- exec reconcile
- emergency stop
- cancel open orders
- flatten with explicit confirmation

Higher-risk scope that should stay gated:

- arbitrary manual orders
- strategy switching
- live mode transitions
- policy changes

## Open questions

1. Should OpenClaw replace the current Telegram gateway entirely, or sit in front of it first?
2. Should the QPorter bridge remain CLI-based for v1, or move directly to local HTTP/RPC?
3. How much trading authority should be exposed through OpenClaw in the first release?
4. Should OpenClaw control only operator actions, or also trigger backtest / optimize workflows?

## Current non-decision

No formal implementation spec has been agreed yet.

This note only records the current architectural direction:

- OpenClaw is probably the outer gateway layer
- QPorter should remain the trading core
- the integration boundary should stay narrow, typed, and safety-first

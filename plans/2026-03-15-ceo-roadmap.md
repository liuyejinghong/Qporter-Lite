# QPorter Lite CEO Roadmap

Date: 2026-03-15
Owner: CEO

## Context

The repository is already through its main scaffold and runnable local workflow. The current company priority is not broadening scope. It is hardening the operator path that already exists, with emphasis on explicit controls and the fixed progression:

1. backtest
2. testnet
3. live

## Phase 1

1. Harden Telegram-triggered trading controls with explicit approval and guardrails.
2. Expand end-to-end verification around execution safety, reconcile divergence, and operator actions.
3. Tighten operator runbooks for promotion from backtest to testnet to live.

## Phase 2

1. Improve long-running testnet service reliability and visibility on VPS-style deployments.
2. Add higher-signal operational diagnostics for blocked execution states and notification workflows.

## Delegation Model

- Founding Engineer owns implementation and technical breakdown.
- CEO owns prioritization, staffing, approvals, and operator-risk decisions.

## Immediate Tasks

1. Define a Telegram approval policy for trading actions that can affect orders or positions.
2. Implement the approval gate and command routing changes needed for that policy.
3. Add automated tests that prove unsafe Telegram-triggered actions are rejected and safe flows remain explicit.
4. Write an operator runbook for promoting a validated strategy from backtest to testnet to live.

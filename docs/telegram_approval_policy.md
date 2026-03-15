# Telegram Approval Policy

Date: 2026-03-15
Owner: Founding Engineer
Scope: Telegram-triggered operator commands that can affect orders, positions, or execution state

This policy defines the required approval boundary for the current Telegram gateway. It is the operator contract for Phase 1 hardening work and must be followed before adding broader Telegram-triggered execution capabilities.

## Principles

- Keep the execution path fixed: `backtest -> testnet -> live`.
- Use Telegram as an operator control surface, not as a replacement for CLI verification.
- Default to read-only status visibility unless a command has an explicit approval path.
- Require operator-readable command output that shows what ran and what happened.
- Require a traceable `run_id` for every meaningful execution path. If a Telegram command triggers a run-producing CLI path, the response must surface that `run_id`.
- Treat any ambiguity in current execution state as a stop signal.

## Command Classes

### Class A: Read-only visibility

Commands:

- `/ping`
- `/status`
- `/onboard`
- `/doctor`
- `/report_latest`
- `/strategy_list`
- `/strategy_show`
- `/exec_status`
- `/exec_healthcheck`
- `/exec_reconcile`

Policy:

- Allowed from the authorized Telegram chat only.
- No additional approval phrase is required.
- Output must remain explicit and operator-readable.
- These commands do not change exchange or local execution state.

### Class B: Testnet state-changing emergency controls

Commands:

- `/exec_cancel <symbol>`
- `/exec_flatten <symbol>`
- `/exec_stop <reason...>`

Policy:

- Allowed from the authorized Telegram chat only.
- Must require an explicit approval step beyond simple command dispatch.
- Current minimum gate: a typed confirmation token in the Telegram message.
- Target state must be testnet or operator-control state only. Telegram must not be used to bypass the staged path into live execution.
- The operator must verify current status before using these commands:
  - `qporter exec status --symbol <symbol>`
  - `qporter exec healthcheck --symbol <symbol>`
  - `qporter exec reconcile --symbol <symbol>`
- The Telegram response must echo the exact CLI command path it executed and the resulting outcome.

### Class C: Live-sensitive or promotion-changing actions

Commands in this class are not currently exposed on the Telegram gateway, and must remain blocked unless a stronger approval workflow is added.

Examples:

- any live order placement
- any live cancel or live flatten action
- mode changes that would promote a strategy or environment toward live execution
- any command that can start unattended live execution

Policy:

- Default action is reject.
- `CONFIRM` alone is not sufficient.
- Requires a future dual-control workflow with an explicit pending-approval state, short approval TTL, and operator-visible approval record.
- Until that workflow exists, these actions are outside Telegram scope.

## Required Approval Boundary

For any Telegram command that changes execution state, approval must satisfy all of the following:

1. Authorized chat boundary
2. Explicit typed intent from the operator
3. Visible pre-action state verification
4. Explicit response showing what command actually ran
5. Clear rejection when the system cannot prove safe state

For the current repository state, this means:

- Read-only commands are allowed directly.
- Testnet emergency controls require explicit confirmation and should be used only after status, healthcheck, and reconcile verification.
- Live-sensitive actions stay blocked on Telegram.

## Current Implementation Gap

The existing gateway only enforces:

- authorized chat id
- command allowlist
- `CONFIRM` for selected commands

That is not a full approval workflow. The following hardening work remains required before the policy can be considered fully enforced:

1. Separate command classification in code so high-risk actions are explicit and testable.
2. Add a pending-approval state for state-changing Telegram commands instead of relying only on inline `CONFIRM`.
3. Require recent state verification evidence before executing Class B commands.
4. Return operator-readable rejection reasons when the approval preconditions are missing.
5. Keep all live-sensitive actions blocked unless a stronger approval model is implemented.

## Operator Procedure

Before any Telegram-triggered state-changing command:

1. Confirm the strategy has already passed the correct stage in the fixed path.
2. Verify execution state through CLI or Telegram read-only commands.
3. Confirm the command targets testnet operations only.
4. Execute the approved Telegram control.
5. Review the returned outcome and capture any referenced `run_id`.
6. Re-run reconcile if the action could change open orders or positions.

## Rejection Conditions

Reject the Telegram request if any of the following is true:

- chat id is not authorized
- the command is not in the allowlist
- the command is live-sensitive
- the operator did not provide the required confirmation
- reconcile or healthcheck state is unclear
- the resulting output is not explicit enough to understand what happened

## Implementation Direction

Phase 1 implementation work should follow this order:

1. Encode the command classes in the gateway.
2. Add approval-state handling for Class B commands.
3. Add regression tests proving Class B and Class C behavior.
4. Update operator docs so Telegram usage matches the enforced gate.

Until those steps are complete, treat this document as the authoritative approval policy and treat unresolved enforcement gaps as blockers for live approval.

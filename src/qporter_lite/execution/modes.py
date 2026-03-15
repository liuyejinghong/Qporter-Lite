from __future__ import annotations

from dataclasses import dataclass

from qporter_lite.core.enums import RuntimeMode


@dataclass(slots=True)
class ModePolicy:
    mode: RuntimeMode
    automated: bool
    requires_live_confirmation: bool
    allows_live_orders: bool


MODE_POLICIES: dict[RuntimeMode, ModePolicy] = {
    RuntimeMode.BACKTEST: ModePolicy(
        mode=RuntimeMode.BACKTEST,
        automated=True,
        requires_live_confirmation=False,
        allows_live_orders=False,
    ),
    RuntimeMode.TESTNET: ModePolicy(
        mode=RuntimeMode.TESTNET,
        automated=True,
        requires_live_confirmation=False,
        allows_live_orders=False,
    ),
    RuntimeMode.LIVE: ModePolicy(
        mode=RuntimeMode.LIVE,
        automated=True,
        requires_live_confirmation=True,
        allows_live_orders=True,
    ),
}


def get_mode_policy(mode: RuntimeMode) -> ModePolicy:
    return MODE_POLICIES[mode]

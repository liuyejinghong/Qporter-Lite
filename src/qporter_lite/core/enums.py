from __future__ import annotations

from enum import Enum


class RuntimeMode(str, Enum):
    BACKTEST = "backtest"
    TESTNET = "testnet"
    LIVE = "live"


class SignalSide(str, Enum):
    LONG = "long"
    SHORT = "short"
    FLAT = "flat"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"


class StrategyStatus(str, Enum):
    ACTIVE = "active"
    DRAFT = "draft"
    ARCHIVED = "archived"

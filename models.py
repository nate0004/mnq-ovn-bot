"""
Domain models for the OVN trading bot.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


class Direction(enum.Enum):
    LONG = "LONG"
    SHORT = "SHORT"


class Bias(enum.Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class OrderType(enum.Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"


class TradeState(enum.Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    TP1_HIT = "TP1_HIT"
    CLOSED = "CLOSED"


@dataclass
class Candle:
    """OHLCV candle."""
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    timeframe: str = "15min"

    @property
    def body_top(self) -> float:
        return max(self.open, self.close)

    @property
    def body_bottom(self) -> float:
        return min(self.open, self.close)

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def range(self) -> float:
        return self.high - self.low


@dataclass
class FVG:
    """Fair Value Gap (3-candle imbalance)."""
    direction: Direction
    top: float        # Upper boundary of the gap
    bottom: float     # Lower boundary of the gap
    timestamp: datetime
    midpoint: float = 0.0

    def __post_init__(self):
        self.midpoint = (self.top + self.bottom) / 2.0


@dataclass
class OvernightRange:
    """Tracked overnight high/low for a session."""
    date: datetime
    high: float = float("-inf")
    low: float = float("inf")
    finalized: bool = False

    @property
    def valid(self) -> bool:
        return self.high > float("-inf") and self.low < float("inf")

    @property
    def range_size(self) -> float:
        return self.high - self.low if self.valid else 0.0


@dataclass
class SwingPoint:
    """A detected swing high or swing low."""
    price: float
    timestamp: datetime
    is_high: bool


@dataclass
class Order:
    """Represents a trade order."""
    id: str
    direction: Direction
    order_type: OrderType
    price: float
    quantity: int
    stop_loss: float
    take_profit: float
    timestamp: datetime
    filled: bool = False
    fill_price: float = 0.0


@dataclass
class Trade:
    """Active or completed trade."""
    id: str
    direction: Direction
    entry_price: float
    quantity: int
    stop_loss: float
    take_profit_1: float          # 1R target (close 50%)
    take_profit_2: float          # Extended target
    state: TradeState = TradeState.PENDING
    entry_time: Optional[datetime] = None
    exit_time: Optional[datetime] = None
    exit_price: float = 0.0
    pnl: float = 0.0
    remaining_qty: int = 0

    def __post_init__(self):
        if self.remaining_qty == 0:
            self.remaining_qty = self.quantity


@dataclass
class SessionState:
    """Tracks state for the current trading session."""
    date: Optional[datetime] = None
    ovn: Optional[OvernightRange] = None
    bias_1h: Bias = Bias.NEUTRAL
    bias_4h: Bias = Bias.NEUTRAL

    breakout_direction: Optional[Direction] = None
    breakout_level: Optional[float] = None
    breakout_detected: bool = False
    retest_detected: bool = False

    active_trade: Optional[Trade] = None
    trades_today: int = 0
    trade_taken: bool = False       # One trade per breakout guard

    fvgs: list[FVG] = field(default_factory=list)
    swing_highs: list[SwingPoint] = field(default_factory=list)
    swing_lows: list[SwingPoint] = field(default_factory=list)

    def reset(self, date: datetime):
        """Reset for a new session day."""
        self.date = date
        self.ovn = OvernightRange(date=date)
        self.breakout_direction = None
        self.breakout_level = None
        self.breakout_detected = False
        self.retest_detected = False
        self.active_trade = None
        self.trades_today = 0
        self.trade_taken = False
        self.fvgs.clear()
        self.swing_highs.clear()
        self.swing_lows.clear()

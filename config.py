"""
Configuration for MNQ OVN Trading Bot.
Edit values below or override via environment variables.
"""

import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SessionConfig:
    """Trading session time windows (UTC+1 / CET)."""
    ovn_start: str = "00:00"          # Overnight range start
    ovn_end: str = "08:30"            # Overnight range end
    trade_cutoff: str = "12:00"       # No new trades after this
    timezone: str = "Europe/Paris"    # UTC+1 with DST handling


@dataclass
class RiskConfig:
    """Risk management parameters."""
    risk_per_trade_pct: float = 1.0       # % of account risked per trade
    account_size: float = 10_000.0        # Account balance
    max_trades_per_session: int = 1       # Hard cap
    tp1_close_pct: float = 0.50           # Close 50% at 1R
    tick_size: float = 0.25               # MNQ tick size
    tick_value: float = 0.50              # MNQ tick value ($0.50 per tick)
    point_value: float = 2.0             # MNQ point value ($2 per point)


@dataclass
class TelegramConfig:
    """Telegram alert credentials."""
    enabled: bool = True
    bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "")


@dataclass
class DataProviderConfig:
    """Data provider settings."""
    provider: str = "mock"                # "mock", "rithmic", "tradovate"
    symbol: str = "MNQ"
    primary_tf: str = "15min"
    bias_timeframes: list[str] = field(default_factory=lambda: ["1H", "4H"])
    history_bars: int = 200               # Bars of history to load


@dataclass
class ExecutionConfig:
    """Execution / broker settings."""
    mode: str = "paper"                   # "paper" or "live"
    broker: str = "mock"                  # "mock", "rithmic", "tradovate"


@dataclass
class BotConfig:
    """Top-level bot configuration."""
    session: SessionConfig = field(default_factory=SessionConfig)
    risk: RiskConfig = field(default_factory=RiskConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    data: DataProviderConfig = field(default_factory=DataProviderConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    log_level: str = "INFO"
    loop_interval_seconds: float = 5.0    # Main loop poll interval


# Singleton used across the application
CONFIG = BotConfig()

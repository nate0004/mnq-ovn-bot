"""
Telegram alert system for trade notifications.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import requests

from config import BotConfig
from models import Direction, Trade, TradeState

logger = logging.getLogger(__name__)


class TelegramAlerter:
    """Sends formatted alerts to a Telegram chat."""

    def __init__(self, config: BotConfig):
        self.enabled = config.telegram.enabled
        self.bot_token = config.telegram.bot_token
        self.chat_id = config.telegram.chat_id
        self._base_url = f"https://api.telegram.org/bot{self.bot_token}"

    def send(self, message: str) -> bool:
        """Send a raw text message."""
        if not self.enabled:
            logger.debug("Telegram disabled — message suppressed")
            return False
        if not self.bot_token or not self.chat_id:
            logger.warning("Telegram credentials missing — alert not sent")
            return False

        try:
            resp = requests.post(
                f"{self._base_url}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": message,
                    "parse_mode": "Markdown",
                },
                timeout=10,
            )
            if resp.status_code == 200:
                logger.info("Telegram alert sent")
                return True
            else:
                logger.error("Telegram API error: %s", resp.text)
                return False
        except Exception as e:
            logger.error("Telegram send failed: %s", e)
            return False

    # ------------------------------------------------------------------
    # Pre-formatted alert helpers
    # ------------------------------------------------------------------

    def alert_setup_detected(
        self, direction: Direction, ovn_high: float, ovn_low: float, bias: str
    ) -> bool:
        msg = (
            f"📊 *MNQ OVN | Setup Detected*\n"
            f"Direction: `{direction.value}`\n"
            f"Bias: `{bias}`\n"
            f"OVN High: `{ovn_high:.2f}`\n"
            f"OVN Low: `{ovn_low:.2f}`\n"
            f"Time: `{datetime.utcnow().strftime('%H:%M UTC')}`"
        )
        return self.send(msg)

    def alert_trade_entered(self, trade: Trade) -> bool:
        msg = (
            f"✅ *MNQ OVN | Entry Confirmed*\n"
            f"Direction: `{trade.direction.value}`\n"
            f"Entry: `{trade.entry_price:.2f}`\n"
            f"SL: `{trade.stop_loss:.2f}`\n"
            f"TP1: `{trade.take_profit_1:.2f}`\n"
            f"TP2: `{trade.take_profit_2:.2f}`\n"
            f"Qty: `{trade.quantity}`\n"
            f"Time: `{datetime.utcnow().strftime('%H:%M UTC')}`"
        )
        return self.send(msg)

    def alert_tp1_hit(self, trade: Trade) -> bool:
        msg = (
            f"🎯 *MNQ OVN | TP1 Hit*\n"
            f"Direction: `{trade.direction.value}`\n"
            f"TP1: `{trade.take_profit_1:.2f}`\n"
            f"SL moved to BE: `{trade.entry_price:.2f}`\n"
            f"Remaining Qty: `{trade.remaining_qty}`\n"
            f"Partial PnL: `${trade.pnl:.2f}`\n"
            f"Time: `{datetime.utcnow().strftime('%H:%M UTC')}`"
        )
        return self.send(msg)

    def alert_trade_closed(self, trade: Trade, reason: str) -> bool:
        msg = (
            f"🔒 *MNQ OVN | Trade Closed*\n"
            f"Reason: `{reason}`\n"
            f"Direction: `{trade.direction.value}`\n"
            f"Entry: `{trade.entry_price:.2f}`\n"
            f"Exit: `{trade.exit_price:.2f}`\n"
            f"Total PnL: `${trade.pnl:.2f}`\n"
            f"Time: `{datetime.utcnow().strftime('%H:%M UTC')}`"
        )
        return self.send(msg)

"""
MNQ OVN Trading Bot — Main Entry Point

Runs a continuous loop that:
  1. Fetches multi-timeframe candle data
  2. Builds the overnight range
  3. Detects breakouts and retests
  4. Enters trades with proper SL/TP
  5. Manages open positions (partial TP, trail to BE)
  6. Sends Telegram alerts on every event
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import time as _time
from datetime import datetime, time

import pytz

from config import CONFIG, BotConfig
from models import Direction, TradeState
from strategy import OVNStrategy
from data_provider import create_data_provider, DataProvider
from execution import create_execution_engine, ExecutionEngine
from alerts import TelegramAlerter

# ──────────────────────────────────────────────────────────────────────
# Logging setup
# ──────────────────────────────────────────────────────────────────────

def setup_logging(config: BotConfig) -> None:
    fmt = "%(asctime)s | %(levelname)-8s | %(name)-20s | %(message)s"
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format=fmt,
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler("ovn_bot.log", encoding="utf-8"),
        ],
    )

logger = logging.getLogger("ovn_bot")


# ──────────────────────────────────────────────────────────────────────
# Bot core
# ──────────────────────────────────────────────────────────────────────

class OVNBot:
    """Main bot controller — orchestrates strategy, data, execution, alerts."""

    def __init__(self, config: BotConfig):
        self.cfg = config
        self.tz = pytz.timezone(config.session.timezone)
        self.strategy = OVNStrategy(config)
        self.data: DataProvider = create_data_provider(config)
        self.execution: ExecutionEngine = create_execution_engine(config)
        self.alerter = TelegramAlerter(config)
        self._running = False
        self._current_date: str = ""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Connect to data + execution, then enter the main loop."""
        setup_logging(self.cfg)
        logger.info("=" * 60)
        logger.info("MNQ OVN Bot starting — mode: %s", self.cfg.execution.mode)
        logger.info("=" * 60)

        self.data.connect()
        self.execution.connect()
        self._running = True

        # Graceful shutdown on SIGINT / SIGTERM
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)

        try:
            self._main_loop()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self) -> None:
        logger.info("Shutting down bot…")
        self._running = False
        self.data.disconnect()
        self.execution.disconnect()
        logger.info("Bot stopped.")

    def _handle_signal(self, sig, frame):
        logger.info("Signal %s received — stopping", sig)
        self._running = False

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _main_loop(self) -> None:
        logger.info("Entering main loop (interval: %.1fs)", self.cfg.loop_interval_seconds)

        while self._running:
            try:
                self._tick()
            except Exception:
                logger.exception("Error in main loop tick")
            _time.sleep(self.cfg.loop_interval_seconds)

    def _tick(self) -> None:
        """Single iteration of the trading loop."""
        now = datetime.now(self.tz)
        today_str = now.strftime("%Y-%m-%d")

        # ── Session reset at midnight ──
        if today_str != self._current_date:
            self._current_date = today_str
            self.strategy.on_new_session(now)
            logger.info("New session: %s", today_str)

        symbol = self.cfg.data.symbol

        # ── 1. Fetch latest candles ──
        candle_15m = self.data.get_latest_candle(symbol, self.cfg.data.primary_tf)
        if candle_15m is None:
            logger.debug("No 15m candle available — skipping tick")
            return

        candles_1h = self.data.get_historical_candles(symbol, "1H", 50)
        candles_4h = self.data.get_historical_candles(symbol, "4H", 50)
        candles_15m = self.data.get_historical_candles(symbol, "15min", 100)

        # ── 2. Update bias ──
        self.strategy.update_bias(candles_1h, candles_4h)

        # ── 3. Build OVN range ──
        self.strategy.update_ovn(candle_15m)

        # ── 4. Detect FVGs and swings on 15m ──
        self.strategy.detect_fvgs(candles_15m[-20:])
        self.strategy.detect_swings(candles_15m[-30:])

        # ── 5. Check for breakout ──
        if not self.strategy.state.breakout_detected:
            bo_dir = self.strategy.check_breakout(candle_15m)
            if bo_dir is not None:
                ovn = self.strategy.state.ovn
                bias = self.strategy.state.bias_1h.value
                logger.info("🔔 Breakout signal: %s", bo_dir.value)
                self.alerter.alert_setup_detected(
                    bo_dir, ovn.high, ovn.low, bias
                )

        # ── 6. Check for retest ──
        if (
            self.strategy.state.breakout_detected
            and not self.strategy.state.retest_detected
            and not self.strategy.state.trade_taken
        ):
            if self.strategy.check_retest(candle_15m):
                logger.info("🔔 Retest confirmed — preparing trade")
                trade = self.strategy.compute_trade(candle_15m)
                if trade is not None:
                    # Execute the trade
                    order = self.execution.submit_market_order(
                        symbol=symbol,
                        direction=trade.direction,
                        quantity=trade.quantity,
                        stop_loss=trade.stop_loss,
                        take_profit=trade.take_profit_1,
                    )
                    if order and order.filled:
                        trade.entry_price = order.fill_price or candle_15m.close
                        self.alerter.alert_trade_entered(trade)
                        logger.info(
                            "Trade %s executed — %s @ %.2f",
                            trade.id, trade.direction.value, trade.entry_price,
                        )

        # ── 7. Manage active trade ──
        trade = self.strategy.state.active_trade
        if trade is not None and trade.state != TradeState.CLOSED:
            current_price = self.data.get_current_price(symbol)
            event = self.strategy.manage_trade(current_price)

            if event == "tp1_hit":
                # Partial close
                close_qty = max(1, int(trade.quantity * self.cfg.risk.tp1_close_pct))
                self.execution.close_position(symbol, close_qty, trade.direction)
                self.alerter.alert_tp1_hit(trade)

            elif event == "stop_loss":
                self.execution.close_position(symbol, trade.remaining_qty, trade.direction)
                self.alerter.alert_trade_closed(trade, "Stop Loss")

            elif event == "tp2_hit":
                self.execution.close_position(symbol, trade.remaining_qty, trade.direction)
                self.alerter.alert_trade_closed(trade, "TP2 Full Target")

        # ── Status log ──
        state = self.strategy.state
        logger.debug(
            "TICK | Price: %.2f | OVN: %s | BO: %s | Retest: %s | Trade: %s",
            candle_15m.close,
            f"{state.ovn.high:.2f}/{state.ovn.low:.2f}" if state.ovn and state.ovn.valid else "N/A",
            state.breakout_detected,
            state.retest_detected,
            state.active_trade.state.value if state.active_trade else "None",
        )


# ──────────────────────────────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────────────────────────────

def main():
    bot = OVNBot(CONFIG)
    bot.start()


if __name__ == "__main__":
    main()

"""
OVN (Overnight Range) Strategy Engine.

Implements:
  - Higher-timeframe bias detection (1H / 4H structure)
  - Overnight range tracking (00:00–08:30 UTC+1)
  - Breakout detection with body-close confirmation
  - Retest entry logic
  - FVG detection for stop-loss placement
  - Swing-point detection for SL / TP2
  - Partial TP (50% at 1R) + trail to breakeven
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, time
from typing import Optional

import pytz

from config import BotConfig
from models import (
    Bias,
    Candle,
    Direction,
    FVG,
    OvernightRange,
    SessionState,
    SwingPoint,
    Trade,
    TradeState,
)

logger = logging.getLogger(__name__)


class OVNStrategy:
    """Core OVN strategy logic."""

    def __init__(self, config: BotConfig):
        self.cfg = config
        self.tz = pytz.timezone(config.session.timezone)
        self.state = SessionState()

        # Parse session times
        self._ovn_start = self._parse_time(config.session.ovn_start)
        self._ovn_end = self._parse_time(config.session.ovn_end)
        self._cutoff = self._parse_time(config.session.trade_cutoff)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def on_new_session(self, date: datetime) -> None:
        """Called at the start of each trading day."""
        self.state.reset(date)
        logger.info("Session reset for %s", date.strftime("%Y-%m-%d"))

    def update_bias(
        self, candles_1h: list[Candle], candles_4h: list[Candle]
    ) -> None:
        """Re-evaluate higher-timeframe bias."""
        self.state.bias_1h = self._compute_bias(candles_1h)
        self.state.bias_4h = self._compute_bias(candles_4h)
        logger.info(
            "Bias updated — 1H: %s | 4H: %s",
            self.state.bias_1h.value,
            self.state.bias_4h.value,
        )

    def update_ovn(self, candle: Candle) -> None:
        """Feed candles to build the overnight range."""
        ovn = self.state.ovn
        if ovn is None or ovn.finalized:
            return

        local_time = self._to_local(candle.timestamp).time()

        if self._in_ovn_window(local_time):
            if candle.high > ovn.high:
                ovn.high = candle.high
            if candle.low < ovn.low:
                ovn.low = candle.low
        elif local_time >= self._ovn_end and not ovn.finalized:
            ovn.finalized = True
            logger.info(
                "OVN finalized — High: %.2f | Low: %.2f | Range: %.2f",
                ovn.high,
                ovn.low,
                ovn.range_size,
            )

    def detect_fvgs(self, candles: list[Candle]) -> None:
        """Scan recent candles for Fair Value Gaps."""
        if len(candles) < 3:
            return
        for i in range(len(candles) - 2):
            c1, c2, c3 = candles[i], candles[i + 1], candles[i + 2]
            # Bullish FVG: gap between c1.high and c3.low
            if c3.low > c1.high:
                fvg = FVG(
                    direction=Direction.LONG,
                    top=c3.low,
                    bottom=c1.high,
                    timestamp=c2.timestamp,
                )
                self.state.fvgs.append(fvg)
            # Bearish FVG: gap between c3.high and c1.low
            elif c3.high < c1.low:
                fvg = FVG(
                    direction=Direction.SHORT,
                    top=c1.low,
                    bottom=c3.high,
                    timestamp=c2.timestamp,
                )
                self.state.fvgs.append(fvg)

    def detect_swings(self, candles: list[Candle], lookback: int = 3) -> None:
        """Identify swing highs and swing lows."""
        self.state.swing_highs.clear()
        self.state.swing_lows.clear()
        if len(candles) < 2 * lookback + 1:
            return
        for i in range(lookback, len(candles) - lookback):
            pivot = candles[i]
            left = candles[i - lookback : i]
            right = candles[i + 1 : i + lookback + 1]
            # Swing high
            if all(pivot.high >= c.high for c in left + right):
                self.state.swing_highs.append(
                    SwingPoint(price=pivot.high, timestamp=pivot.timestamp, is_high=True)
                )
            # Swing low
            if all(pivot.low <= c.low for c in left + right):
                self.state.swing_lows.append(
                    SwingPoint(price=pivot.low, timestamp=pivot.timestamp, is_high=False)
                )

    def check_breakout(self, candle: Candle) -> Optional[Direction]:
        """
        Check if the current candle breaks the OVN range with a body close.
        Returns the breakout direction or None.
        """
        ovn = self.state.ovn
        if ovn is None or not ovn.finalized or not ovn.valid:
            return None
        if self.state.breakout_detected:
            return None  # Already had a breakout

        aligned_bias = self._get_aligned_bias()

        # Bullish breakout: body close above OVN high
        if candle.close > ovn.high and aligned_bias in (Bias.BULLISH, Bias.NEUTRAL):
            self.state.breakout_detected = True
            self.state.breakout_direction = Direction.LONG
            self.state.breakout_level = ovn.high
            logger.info(
                "BULLISH breakout detected — Close %.2f > OVN High %.2f",
                candle.close,
                ovn.high,
            )
            return Direction.LONG

        # Bearish breakout: body close below OVN low
        if candle.close < ovn.low and aligned_bias in (Bias.BEARISH, Bias.NEUTRAL):
            self.state.breakout_detected = True
            self.state.breakout_direction = Direction.SHORT
            self.state.breakout_level = ovn.low
            logger.info(
                "BEARISH breakout detected — Close %.2f < OVN Low %.2f",
                candle.close,
                ovn.low,
            )
            return Direction.SHORT

        return None

    def check_retest(self, candle: Candle) -> bool:
        """
        After breakout, check if price retests the broken level and closes
        in the breakout direction.
        """
        if not self.state.breakout_detected or self.state.retest_detected:
            return False
        if self.state.breakout_level is None or self.state.breakout_direction is None:
            return False

        level = self.state.breakout_level
        direction = self.state.breakout_direction

        if direction == Direction.LONG:
            # Price touches or wicks to the level, then closes above it
            touched = candle.low <= level
            confirmed = candle.close > level and candle.is_bullish
        else:
            # Price touches or wicks to the level, then closes below it
            touched = candle.high >= level
            confirmed = candle.close < level and candle.is_bearish

        if touched and confirmed:
            self.state.retest_detected = True
            logger.info(
                "RETEST confirmed — Direction: %s | Level: %.2f | Close: %.2f",
                direction.value,
                level,
                candle.close,
            )
            return True

        return False

    def compute_trade(self, entry_candle: Candle) -> Optional[Trade]:
        """
        Build a Trade object with SL / TP levels once retest is confirmed.
        Enforces: max 1 trade per session, time filter, bias alignment.
        """
        if self.state.trade_taken:
            logger.debug("Trade already taken this session — skipping")
            return None
        if self.state.trades_today >= self.cfg.risk.max_trades_per_session:
            logger.debug("Max trades reached for today")
            return None

        local_time = self._to_local(entry_candle.timestamp).time()
        if local_time >= self._cutoff:
            logger.debug("Past trade cutoff (%s) — skipping", self._cutoff)
            return None

        direction = self.state.breakout_direction
        if direction is None:
            return None

        entry_price = entry_candle.close
        sl = self._compute_stop_loss(direction, entry_price)
        risk_distance = abs(entry_price - sl)
        if risk_distance < self.cfg.risk.tick_size:
            logger.warning("Risk distance too small (%.2f) — skipping", risk_distance)
            return None

        tp1 = self._compute_tp1(direction, entry_price, risk_distance)
        tp2 = self._compute_tp2(direction, entry_price)
        qty = self._compute_position_size(risk_distance)

        trade = Trade(
            id=str(uuid.uuid4())[:8],
            direction=direction,
            entry_price=entry_price,
            quantity=qty,
            stop_loss=sl,
            take_profit_1=tp1,
            take_profit_2=tp2,
            state=TradeState.ACTIVE,
            entry_time=entry_candle.timestamp,
        )

        self.state.active_trade = trade
        self.state.trade_taken = True
        self.state.trades_today += 1

        logger.info(
            "TRADE CREATED — ID: %s | %s | Entry: %.2f | SL: %.2f | TP1: %.2f | TP2: %.2f | Qty: %d",
            trade.id,
            direction.value,
            entry_price,
            sl,
            tp1,
            tp2,
            qty,
        )
        return trade

    def manage_trade(self, current_price: float) -> Optional[str]:
        """
        Manage an active trade: check SL, TP1 (partial close + move to BE), TP2.
        Returns an event string or None.
        """
        trade = self.state.active_trade
        if trade is None or trade.state == TradeState.CLOSED:
            return None

        if trade.direction == Direction.LONG:
            return self._manage_long(trade, current_price)
        else:
            return self._manage_short(trade, current_price)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _manage_long(self, trade: Trade, price: float) -> Optional[str]:
        # Stop loss hit
        if price <= trade.stop_loss:
            trade.state = TradeState.CLOSED
            trade.exit_price = trade.stop_loss
            trade.pnl = (trade.stop_loss - trade.entry_price) * trade.remaining_qty * self.cfg.risk.point_value
            logger.info("STOP LOSS HIT — Trade %s closed at %.2f | PnL: %.2f", trade.id, trade.stop_loss, trade.pnl)
            return "stop_loss"

        # TP1 hit (first time)
        if trade.state == TradeState.ACTIVE and price >= trade.take_profit_1:
            close_qty = max(1, int(trade.quantity * self.cfg.risk.tp1_close_pct))
            partial_pnl = (trade.take_profit_1 - trade.entry_price) * close_qty * self.cfg.risk.point_value
            trade.remaining_qty -= close_qty
            trade.stop_loss = trade.entry_price  # Move SL to breakeven
            trade.state = TradeState.TP1_HIT
            trade.pnl += partial_pnl
            logger.info(
                "TP1 HIT — Closed %d contracts at %.2f | SL moved to BE (%.2f) | Partial PnL: %.2f",
                close_qty, trade.take_profit_1, trade.entry_price, partial_pnl,
            )
            return "tp1_hit"

        # TP2 hit
        if trade.state == TradeState.TP1_HIT and price >= trade.take_profit_2:
            remaining_pnl = (trade.take_profit_2 - trade.entry_price) * trade.remaining_qty * self.cfg.risk.point_value
            trade.pnl += remaining_pnl
            trade.state = TradeState.CLOSED
            trade.exit_price = trade.take_profit_2
            logger.info("TP2 HIT — Trade %s fully closed at %.2f | Total PnL: %.2f", trade.id, trade.take_profit_2, trade.pnl)
            return "tp2_hit"

        return None

    def _manage_short(self, trade: Trade, price: float) -> Optional[str]:
        # Stop loss hit
        if price >= trade.stop_loss:
            trade.state = TradeState.CLOSED
            trade.exit_price = trade.stop_loss
            trade.pnl = (trade.entry_price - trade.stop_loss) * trade.remaining_qty * self.cfg.risk.point_value
            logger.info("STOP LOSS HIT — Trade %s closed at %.2f | PnL: %.2f", trade.id, trade.stop_loss, trade.pnl)
            return "stop_loss"

        # TP1 hit
        if trade.state == TradeState.ACTIVE and price <= trade.take_profit_1:
            close_qty = max(1, int(trade.quantity * self.cfg.risk.tp1_close_pct))
            partial_pnl = (trade.entry_price - trade.take_profit_1) * close_qty * self.cfg.risk.point_value
            trade.remaining_qty -= close_qty
            trade.stop_loss = trade.entry_price  # Move to BE
            trade.state = TradeState.TP1_HIT
            trade.pnl += partial_pnl
            logger.info(
                "TP1 HIT — Closed %d contracts at %.2f | SL moved to BE (%.2f) | Partial PnL: %.2f",
                close_qty, trade.take_profit_1, trade.entry_price, partial_pnl,
            )
            return "tp1_hit"

        # TP2 hit
        if trade.state == TradeState.TP1_HIT and price <= trade.take_profit_2:
            remaining_pnl = (trade.entry_price - trade.take_profit_2) * trade.remaining_qty * self.cfg.risk.point_value
            trade.pnl += remaining_pnl
            trade.state = TradeState.CLOSED
            trade.exit_price = trade.take_profit_2
            logger.info("TP2 HIT — Trade %s fully closed at %.2f | Total PnL: %.2f", trade.id, trade.take_profit_2, trade.pnl)
            return "tp2_hit"

        return None

    def _compute_bias(self, candles: list[Candle]) -> Bias:
        """
        Determine market structure from recent candles.
        Bullish = Higher Highs + Higher Lows
        Bearish = Lower Highs + Lower Lows
        """
        if len(candles) < 6:
            return Bias.NEUTRAL

        recent = candles[-6:]
        highs = [c.high for c in recent]
        lows = [c.low for c in recent]

        hh = all(highs[i] >= highs[i - 1] for i in range(1, len(highs)))
        hl = all(lows[i] >= lows[i - 1] for i in range(1, len(lows)))
        lh = all(highs[i] <= highs[i - 1] for i in range(1, len(highs)))
        ll = all(lows[i] <= lows[i - 1] for i in range(1, len(lows)))

        # Looser check: at least 4 out of 5 transitions
        hh_count = sum(1 for i in range(1, len(highs)) if highs[i] >= highs[i - 1])
        hl_count = sum(1 for i in range(1, len(lows)) if lows[i] >= lows[i - 1])
        lh_count = sum(1 for i in range(1, len(highs)) if highs[i] <= highs[i - 1])
        ll_count = sum(1 for i in range(1, len(lows)) if lows[i] <= lows[i - 1])

        threshold = 3  # out of 5

        if hh_count >= threshold and hl_count >= threshold:
            return Bias.BULLISH
        if lh_count >= threshold and ll_count >= threshold:
            return Bias.BEARISH
        return Bias.NEUTRAL

    def _get_aligned_bias(self) -> Bias:
        """Both timeframes must agree, otherwise NEUTRAL."""
        if self.state.bias_1h == self.state.bias_4h:
            return self.state.bias_1h
        return Bias.NEUTRAL

    def _compute_stop_loss(self, direction: Direction, entry: float) -> float:
        """Place SL beyond nearest FVG, or nearest swing point."""
        if direction == Direction.LONG:
            # Look for bearish FVGs or swing lows below entry
            fvg = self._nearest_fvg_below(entry)
            if fvg:
                return fvg.bottom - self.cfg.risk.tick_size
            swing = self._nearest_swing_low(entry)
            if swing:
                return swing.price - self.cfg.risk.tick_size
            # Fallback: use OVN low
            if self.state.ovn and self.state.ovn.valid:
                return self.state.ovn.low - self.cfg.risk.tick_size
            return entry - 20.0  # Emergency fallback
        else:
            fvg = self._nearest_fvg_above(entry)
            if fvg:
                return fvg.top + self.cfg.risk.tick_size
            swing = self._nearest_swing_high(entry)
            if swing:
                return swing.price + self.cfg.risk.tick_size
            if self.state.ovn and self.state.ovn.valid:
                return self.state.ovn.high + self.cfg.risk.tick_size
            return entry + 20.0

    def _compute_tp1(
        self, direction: Direction, entry: float, risk: float
    ) -> float:
        """1R target."""
        if direction == Direction.LONG:
            return entry + risk
        return entry - risk

    def _compute_tp2(self, direction: Direction, entry: float) -> float:
        """Extended target: nearest opposing swing point."""
        if direction == Direction.LONG:
            candidates = [s.price for s in self.state.swing_highs if s.price > entry]
            return min(candidates) if candidates else entry + 40.0
        else:
            candidates = [s.price for s in self.state.swing_lows if s.price < entry]
            return max(candidates) if candidates else entry - 40.0

    def _compute_position_size(self, risk_distance: float) -> int:
        """Fixed fractional risk sizing."""
        risk_amount = self.cfg.risk.account_size * (self.cfg.risk.risk_per_trade_pct / 100)
        risk_per_contract = risk_distance * self.cfg.risk.point_value
        qty = int(risk_amount / risk_per_contract) if risk_per_contract > 0 else 1
        return max(1, qty)

    def _nearest_fvg_below(self, price: float) -> Optional[FVG]:
        candidates = [f for f in self.state.fvgs if f.top < price]
        return max(candidates, key=lambda f: f.top) if candidates else None

    def _nearest_fvg_above(self, price: float) -> Optional[FVG]:
        candidates = [f for f in self.state.fvgs if f.bottom > price]
        return min(candidates, key=lambda f: f.bottom) if candidates else None

    def _nearest_swing_low(self, price: float) -> Optional[SwingPoint]:
        candidates = [s for s in self.state.swing_lows if s.price < price]
        return max(candidates, key=lambda s: s.price) if candidates else None

    def _nearest_swing_high(self, price: float) -> Optional[SwingPoint]:
        candidates = [s for s in self.state.swing_highs if s.price > price]
        return min(candidates, key=lambda s: s.price) if candidates else None

    def _in_ovn_window(self, t: time) -> bool:
        """Check if time is within overnight range window."""
        if self._ovn_start <= self._ovn_end:
            return self._ovn_start <= t < self._ovn_end
        # Crosses midnight
        return t >= self._ovn_start or t < self._ovn_end

    def _to_local(self, dt: datetime) -> datetime:
        if dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        return dt.astimezone(self.tz)

    @staticmethod
    def _parse_time(s: str) -> time:
        parts = s.split(":")
        return time(int(parts[0]), int(parts[1]))

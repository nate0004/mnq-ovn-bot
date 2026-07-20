"""
Pluggable data provider layer.
Provides historical + real-time candle data for multiple timeframes.
"""

from __future__ import annotations

import abc
import logging
import random
from datetime import datetime, timedelta
from typing import Optional

from models import Candle
from config import BotConfig

logger = logging.getLogger(__name__)


class DataProvider(abc.ABC):
    """Abstract base for all data providers."""

    @abc.abstractmethod
    def connect(self) -> None:
        ...

    @abc.abstractmethod
    def disconnect(self) -> None:
        ...

    @abc.abstractmethod
    def get_historical_candles(
        self, symbol: str, timeframe: str, count: int
    ) -> list[Candle]:
        ...

    @abc.abstractmethod
    def get_latest_candle(self, symbol: str, timeframe: str) -> Optional[Candle]:
        ...

    @abc.abstractmethod
    def get_current_price(self, symbol: str) -> float:
        ...


class MockDataProvider(DataProvider):
    """
    Generates synthetic MNQ-like data for testing.
    Simulates realistic price action around ~18000 with intraday swings.
    """

    def __init__(self, config: BotConfig):
        self.config = config
        self._connected = False
        self._base_price = 18000.0
        self._last_price = self._base_price
        self._candle_cache: dict[str, list[Candle]] = {}
        self._tick_counter = 0

    def connect(self) -> None:
        logger.info("MockDataProvider connected")
        self._connected = True
        self._seed_history()

    def disconnect(self) -> None:
        logger.info("MockDataProvider disconnected")
        self._connected = False

    def _seed_history(self) -> None:
        """Generate initial historical candles for all timeframes."""
        now = datetime.utcnow()
        for tf in [self.config.data.primary_tf] + self.config.data.bias_timeframes:
            minutes = self._tf_to_minutes(tf)
            candles: list[Candle] = []
            price = self._base_price - random.uniform(50, 150)
            for i in range(self.config.data.history_bars, 0, -1):
                ts = now - timedelta(minutes=minutes * i)
                c = self._generate_candle(price, ts, tf, minutes)
                candles.append(c)
                price = c.close
            self._candle_cache[tf] = candles
            self._last_price = price
        logger.info(
            "Seeded %d bars per timeframe for %s",
            self.config.data.history_bars,
            list(self._candle_cache.keys()),
        )

    def _generate_candle(
        self, base: float, ts: datetime, tf: str, minutes: int
    ) -> Candle:
        volatility = 8.0 * (minutes / 15)  # Scale vol by timeframe
        drift = random.gauss(0, 1) * volatility
        open_ = base
        close = open_ + drift
        high = max(open_, close) + abs(random.gauss(0, volatility * 0.4))
        low = min(open_, close) - abs(random.gauss(0, volatility * 0.4))
        return Candle(
            timestamp=ts,
            open=round(open_, 2),
            high=round(high, 2),
            low=round(low, 2),
            close=round(close, 2),
            volume=random.randint(100, 5000),
            timeframe=tf,
        )

    def get_historical_candles(
        self, symbol: str, timeframe: str, count: int
    ) -> list[Candle]:
        candles = self._candle_cache.get(timeframe, [])
        return candles[-count:]

    def get_latest_candle(self, symbol: str, timeframe: str) -> Optional[Candle]:
        candles = self._candle_cache.get(timeframe, [])
        if not candles:
            return None

        # Generate a fresh candle and append
        last = candles[-1]
        minutes = self._tf_to_minutes(timeframe)
        next_ts = last.timestamp + timedelta(minutes=minutes)
        new_candle = self._generate_candle(last.close, next_ts, timeframe, minutes)
        candles.append(new_candle)

        # Keep cache bounded
        if len(candles) > self.config.data.history_bars + 50:
            self._candle_cache[timeframe] = candles[-self.config.data.history_bars :]

        self._last_price = new_candle.close
        return new_candle

    def get_current_price(self, symbol: str) -> float:
        # Add small tick noise
        self._last_price += random.gauss(0, 0.5)
        return round(self._last_price, 2)

    @staticmethod
    def _tf_to_minutes(tf: str) -> int:
        mapping = {"1min": 1, "5min": 5, "15min": 15, "30min": 30, "1H": 60, "4H": 240}
        return mapping.get(tf, 15)


def create_data_provider(config: BotConfig) -> DataProvider:
    """Factory: returns the configured data provider."""
    providers = {
        "mock": MockDataProvider,
    }
    provider_cls = providers.get(config.data.provider)
    if provider_cls is None:
        raise ValueError(
            f"Unknown data provider '{config.data.provider}'. "
            f"Available: {list(providers.keys())}"
        )
    return provider_cls(config)

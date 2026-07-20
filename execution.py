"""
Execution layer — abstract broker interface with mock implementation.
"""

from __future__ import annotations

import abc
import logging
import uuid
from datetime import datetime
from typing import Optional

from config import BotConfig
from models import Direction, Order, OrderType, Trade, TradeState

logger = logging.getLogger(__name__)


class ExecutionEngine(abc.ABC):
    """Abstract execution interface for any broker."""

    @abc.abstractmethod
    def connect(self) -> None:
        ...

    @abc.abstractmethod
    def disconnect(self) -> None:
        ...

    @abc.abstractmethod
    def submit_market_order(
        self,
        symbol: str,
        direction: Direction,
        quantity: int,
        stop_loss: float,
        take_profit: float,
    ) -> Optional[Order]:
        ...

    @abc.abstractmethod
    def submit_limit_order(
        self,
        symbol: str,
        direction: Direction,
        quantity: int,
        limit_price: float,
        stop_loss: float,
        take_profit: float,
    ) -> Optional[Order]:
        ...

    @abc.abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        ...

    @abc.abstractmethod
    def close_position(self, symbol: str, quantity: int, direction: Direction) -> bool:
        ...

    @abc.abstractmethod
    def modify_stop_loss(self, order_id: str, new_sl: float) -> bool:
        ...

    @abc.abstractmethod
    def get_position(self, symbol: str) -> Optional[dict]:
        ...


class MockExecutionEngine(ExecutionEngine):
    """
    Simulated execution for paper trading / testing.
    All orders fill immediately at requested price.
    """

    def __init__(self, config: BotConfig):
        self.config = config
        self._connected = False
        self._orders: dict[str, Order] = {}
        self._positions: dict[str, dict] = {}

    def connect(self) -> None:
        logger.info("MockExecutionEngine connected (paper mode)")
        self._connected = True

    def disconnect(self) -> None:
        logger.info("MockExecutionEngine disconnected")
        self._connected = False

    def submit_market_order(
        self,
        symbol: str,
        direction: Direction,
        quantity: int,
        stop_loss: float,
        take_profit: float,
    ) -> Optional[Order]:
        price = self._get_simulated_fill(symbol)
        order = Order(
            id=str(uuid.uuid4())[:8],
            direction=direction,
            order_type=OrderType.MARKET,
            price=price,
            quantity=quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
            timestamp=datetime.utcnow(),
            filled=True,
            fill_price=price,
        )
        self._orders[order.id] = order
        self._update_position(symbol, direction, quantity, price)
        logger.info(
            "MARKET ORDER FILLED — %s %s x%d @ %.2f | SL: %.2f | TP: %.2f",
            direction.value, symbol, quantity, price, stop_loss, take_profit,
        )
        return order

    def submit_limit_order(
        self,
        symbol: str,
        direction: Direction,
        quantity: int,
        limit_price: float,
        stop_loss: float,
        take_profit: float,
    ) -> Optional[Order]:
        order = Order(
            id=str(uuid.uuid4())[:8],
            direction=direction,
            order_type=OrderType.LIMIT,
            price=limit_price,
            quantity=quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
            timestamp=datetime.utcnow(),
            filled=True,  # Mock: instant fill
            fill_price=limit_price,
        )
        self._orders[order.id] = order
        self._update_position(symbol, direction, quantity, limit_price)
        logger.info(
            "LIMIT ORDER FILLED — %s %s x%d @ %.2f",
            direction.value, symbol, quantity, limit_price,
        )
        return order

    def cancel_order(self, order_id: str) -> bool:
        if order_id in self._orders:
            del self._orders[order_id]
            logger.info("Order %s cancelled", order_id)
            return True
        return False

    def close_position(self, symbol: str, quantity: int, direction: Direction) -> bool:
        if symbol in self._positions:
            pos = self._positions[symbol]
            pos["quantity"] = max(0, pos["quantity"] - quantity)
            if pos["quantity"] == 0:
                del self._positions[symbol]
            logger.info("Position closed — %s x%d", symbol, quantity)
            return True
        return False

    def modify_stop_loss(self, order_id: str, new_sl: float) -> bool:
        if order_id in self._orders:
            self._orders[order_id].stop_loss = new_sl
            logger.info("SL modified — Order %s → %.2f", order_id, new_sl)
            return True
        return False

    def get_position(self, symbol: str) -> Optional[dict]:
        return self._positions.get(symbol)

    def _get_simulated_fill(self, symbol: str) -> float:
        # In a real broker, this would be the current market price
        # For mock, we return 0 and let the caller set the price
        return 0.0

    def _update_position(
        self, symbol: str, direction: Direction, qty: int, price: float
    ) -> None:
        self._positions[symbol] = {
            "symbol": symbol,
            "direction": direction.value,
            "quantity": qty,
            "avg_price": price,
        }


def create_execution_engine(config: BotConfig) -> ExecutionEngine:
    """Factory: returns the configured execution engine."""
    engines = {
        "mock": MockExecutionEngine,
    }
    engine_cls = engines.get(config.execution.broker)
    if engine_cls is None:
        raise ValueError(
            f"Unknown broker '{config.execution.broker}'. "
            f"Available: {list(engines.keys())}"
        )
    return engine_cls(config)

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
import time
from typing import Any


@dataclass
class Signal:
    strategy: str
    symbol: str
    side: str                 # LONG / SHORT
    price: float
    reason: str
    timestamp: float


class BaseStrategy(ABC):
    name = "base"

    def __init__(self, cooldown: int = 60):
        self.cooldown = cooldown
        self._last_signal: dict[str, float] = {}

    def _cooldown_ok(self, symbol: str) -> bool:
        now = time.time()
        if now - self._last_signal.get(symbol, 0) < self.cooldown:
            return False
        self._last_signal[symbol] = now
        return True

    @abstractmethod
    def analyze(self, book: Any) -> Signal | None:
        raise NotImplementedError

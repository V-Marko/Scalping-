
from .base_strategy import BaseStrategy, Signal
from config import BOOK_TOP_LEVELS, MIN_WALL_NOTIONAL_USDT
import time


class LiquiditySweep(BaseStrategy):
    """
    Отслеживает исчезновение крупных заявок.
    История каждой монеты хранится отдельно.
    """

    name = "liquidity_sweep"

    def __init__(self, cooldown: int = 90):
        super().__init__(cooldown)

        # Отдельная история для каждой торговой пары.
        self.previous_walls = {}

    def analyze(self, book):
        if not book or not book.is_fresh():
            return None

        symbol = book.symbol

        # Получаем историю только текущей монеты.
        previous = self.previous_walls.get(symbol, {})

        current = {}

        for side in ("bid", "ask"):
            levels = book.top(side, BOOK_TOP_LEVELS)

            for price, qty in levels:
                value = price * qty

                if value >= MIN_WALL_NOTIONAL_USDT:
                    current[(side, price)] = value

        # Первое наблюдение используется только для создания истории.
        if symbol not in self.previous_walls:
            self.previous_walls[symbol] = current
            return None

        vanished = [
            (key, value)
            for key, value in previous.items()
            if key not in current
        ]

        # Обновляем историю только этой монеты.
        self.previous_walls[symbol] = current

        if not vanished:
            return None

        # Выбираем крупнейшую исчезнувшую стенку.
        (side, price), value = max(
            vanished,
            key=lambda item: item[1]
        )

        if not self._cooldown_ok(symbol):
            return None

        direction = "SHORT" if side == "bid" else "LONG"

        return Signal(
            strategy=self.name,
            symbol=symbol,
            side=direction,
            price=book.mid_price,
            reason=(
                f"Large {side.upper()} level disappeared "
                f"near {price:g}; "
                f"previous size {value:,.0f} USDT. "
                f"Cancellation or execution possible."
            ),
            timestamp=time.time()
        )

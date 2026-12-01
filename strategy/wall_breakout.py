from .base_strategy import BaseStrategy, Signal
from config import BOOK_TOP_LEVELS, MIN_WALL_NOTIONAL_USDT
import time


class WallBreakout(BaseStrategy):
    """Сигнал, когда цена приблизилась к большой стенке."""
    name = "wall_breakout"

    def __init__(self, proximity_pct: float = 0.12, cooldown: int = 90):
        super().__init__(cooldown)
        self.proximity_pct = proximity_pct

    def analyze(self, book):
        if not book or not book.is_fresh() or not book.mid_price:
            return None
        candidates = []
        for side, levels in (("bid", book.top("bid", BOOK_TOP_LEVELS)),
                             ("ask", book.top("ask", BOOK_TOP_LEVELS))):
            for price, qty in levels:
                value = price * qty
                dist = abs(price-book.mid_price)/book.mid_price*100
                if value >= MIN_WALL_NOTIONAL_USDT and dist <= self.proximity_pct:
                    candidates.append((dist, side, price, value))
        if not candidates or not self._cooldown_ok(book.symbol):
            return None
        dist, side, price, value = min(candidates)
        direction = "SHORT" if side == "ask" else "LONG"
        return Signal(self.name, book.symbol, direction, book.mid_price,
                      f"Price near {side.upper()} wall {value:,.0f} USDT at {price:g}; "
                      "breakout is NOT confirmed", time.time())

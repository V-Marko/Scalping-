from .base_strategy import BaseStrategy, Signal
from config import BOOK_TOP_LEVELS, WALL_MULTIPLIER, MIN_WALL_NOTIONAL_USDT
import statistics
import time


class WallReversal(BaseStrategy):
    """Ищет крупную стенку рядом с ценой; выдаёт наблюдательный сигнал."""
    name = "wall_reversal"

    def __init__(self, proximity_pct: float = 0.35, cooldown: int = 90):
        super().__init__(cooldown)
        self.proximity_pct = proximity_pct

    def analyze(self, book):
        if not book or not book.is_fresh() or not book.mid_price:
            return None
        for side, levels in (("bid", book.top("bid", BOOK_TOP_LEVELS)),
                             ("ask", book.top("ask", BOOK_TOP_LEVELS))):
            notionals = [p*q for p, q in levels if p*q > 0]
            if len(notionals) < 3:
                continue
            median = statistics.median(notionals)
            for price, qty in levels:
                notional = price * qty
                distance = abs(price - book.mid_price) / book.mid_price * 100
                if (notional >= MIN_WALL_NOTIONAL_USDT
                        and notional >= median * WALL_MULTIPLIER
                        and distance <= self.proximity_pct):
                    # Bid wall потенциально поддерживает цену; ask wall — сопротивление.
                    signal_side = "LONG" if side == "bid" else "SHORT"
                    if not self._cooldown_ok(book.symbol):
                        return None
                    return Signal(self.name, book.symbol, signal_side, book.mid_price,
                                  f"{side.upper()} wall {notional:,.0f} USDT at {price:g} "
                                  f"({distance:.3f}% from mid)", time.time())
        return None

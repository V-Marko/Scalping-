from .base_strategy import BaseStrategy, Signal
from config import BOOK_TOP_LEVELS
import time


class OrderBookImbalance(BaseStrategy):
    """Сигнал при выраженном перевесе объёма bid или ask."""
    name = "orderbook_imbalance"

    def __init__(self, threshold: float = 0.65, cooldown: int = 60):
        super().__init__(cooldown)
        self.threshold = threshold

    def analyze(self, book):
        if not book or not book.is_fresh():
            return None
        bids, asks = book.top("bid", BOOK_TOP_LEVELS), book.top("ask", BOOK_TOP_LEVELS)
        bid_value = sum(p * q for p, q in bids)
        ask_value = sum(p * q for p, q in asks)
        total = bid_value + ask_value
        if total <= 0:
            return None
        bid_ratio = bid_value / total
        side = "LONG" if bid_ratio >= self.threshold else "SHORT" if bid_ratio <= 1-self.threshold else None
        if not side or not self._cooldown_ok(book.symbol):
            return None
        return Signal(self.name, book.symbol, side, book.mid_price,
                      f"Bid/Ask notional ratio: {bid_ratio:.1%}/{1-bid_ratio:.1%}", time.time())

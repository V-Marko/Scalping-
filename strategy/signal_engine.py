from __future__ import annotations

from collections import defaultdict, deque
import time

from config import (
    MIN_WALL_LIFETIME_SECONDS, WALL_NEAR_DISTANCE_PCT,
    MIN_ABSORPTION_RATIO, MIN_ABSORPTION_TRADES,
    MIN_WALL_STABILITY_RATIO, MAX_WALL_SINGLE_UPDATE_DROP,
    MIN_WALL_REPLENISH_RATIO, MAX_WALL_RAPID_DROP,
    MAX_ENTRY_SPREAD_PCT,
    REACTION_LOOKBACK_SECONDS, REACTION_PCT, STALE_BOOK_SECONDS,
)
from core.models import BookState, Instrument, Wall, Signal
from strategy.risk_manager import RiskManager


class SignalEngine:
    """Requires persistent wall + proximity + absorption + price reaction."""

    def __init__(self, risk_manager: RiskManager):
        self.risk = risk_manager
        self.prices = defaultdict(lambda: deque(maxlen=2000))
        self.used_wall_ids: set[str] = set()
        self.last_signal_by_symbol: dict[str, Signal] = {}

    def on_price(self, symbol: str, price: float, timestamp: float | None = None):
        if price <= 0:
            return
        self.prices[symbol].append((timestamp or time.time(), price))

    def _reaction(self, symbol: str, side: str, current: float, tick: float, now: float):
        samples = [
            price for ts, price in self.prices[symbol]
            if now - ts <= REACTION_LOOKBACK_SECONDS
        ]
        if len(samples) < 2:
            return False
        # Отскок: не меньше REACTION_PCT от цены и не меньше 1 тика.
        move = max(tick, current * REACTION_PCT / 100.0)
        if side == "LONG":
            return current >= min(samples) + move
        return current <= max(samples) - move

    def evaluate(
        self, book: BookState, instrument: Instrument, walls: list[Wall],
        now: float | None = None
    ) -> list[Signal]:
        now = now or time.time()
        if not book.is_fresh(STALE_BOOK_SECONDS):
            return []

        mid = book.mid_price()
        if mid <= 0:
            return []

        spread_pct = book.spread() / mid * 100.0
        if spread_pct > MAX_ENTRY_SPREAD_PCT:
            return []

        self.on_price(book.symbol, mid, now)
        output = []

        for wall in walls:
            if wall.wall_id in self.used_wall_ids:
                continue
            if wall.lifetime < MIN_WALL_LIFETIME_SECONDS:
                continue
            if wall.stability_ratio < MIN_WALL_STABILITY_RATIO:
                continue
            if wall.last_change_ratio > MAX_WALL_SINGLE_UPDATE_DROP:
                continue

            # The wall must have received new displayed liquidity.
            if wall.replenish_ratio < MIN_WALL_REPLENISH_RATIO:
                continue

            # A sudden disappearance/cut is an immediate veto.
            if wall.last_change_ratio > MAX_WALL_RAPID_DROP:
                continue
            distance_pct = abs(mid - wall.center_price) / mid * 100
            if distance_pct > WALL_NEAR_DISTANCE_PCT:
                continue

            side = "LONG" if wall.side == "BID" else "SHORT"
            if wall.absorption_ratio < MIN_ABSORPTION_RATIO:
                continue
            if wall.absorption_trade_count < MIN_ABSORPTION_TRADES:
                continue
            if not self._reaction(book.symbol, side, mid, instrument.tick_size, now):
                continue

            # Final confirmation on the exact book update immediately before entry.
            if not wall.active or wall.notional <= 0:
                continue
            if wall.stability_ratio < MIN_WALL_STABILITY_RATIO:
                continue
            if wall.last_change_ratio > MAX_WALL_RAPID_DROP:
                continue
            final_distance_pct = abs(mid - wall.center_price) / mid * 100.0
            if final_distance_pct > WALL_NEAR_DISTANCE_PCT:
                continue

            # One open/active signal per symbol; opposite signal is blocked.
            previous = self.last_signal_by_symbol.get(book.symbol)
            if previous and previous.side != side:
                continue

            signal = self.risk.make_signal(side, wall, mid, instrument, now, spread=book.spread())
            if signal:
                self.used_wall_ids.add(wall.wall_id)
                self.last_signal_by_symbol[book.symbol] = signal
                output.append(signal)
        return output

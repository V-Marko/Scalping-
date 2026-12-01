from __future__ import annotations

import statistics
import uuid
from config import (
    SEARCH_DISTANCE_PCT, WALL_MIN_NOTIONAL_USDT,
    WALL_RELATIVE_MULTIPLIER, WALL_CLUSTER_GAP_TICKS,
)
from core.models import Wall, BookState, Instrument


class WallDetector:
    """Detects unusually large adjacent liquidity clusters around mid-price."""

    def detect(self, book: BookState, instrument: Instrument, now: float) -> list[Wall]:
        mid = book.mid_price()
        if not book.ready or mid <= 0:
            return []

        walls: list[Wall] = []
        max_distance = mid * SEARCH_DISTANCE_PCT / 100
        tick = instrument.tick_size

        for side in ("BID", "ASK"):
            levels = book.top_levels(side, 50)
            levels = [
                (price, qty) for price, qty in levels
                if qty > 0 and abs(price - mid) <= max_distance
            ]
            if not levels:
                continue

            # Реальный шаг цены берём из самого стакана: tick_size, угаданный по
            # строке цены (например "58888.60"), может быть меньше настоящего (0.1).
            prices = [price for price, _ in levels]
            diffs = [abs(b - a) for a, b in zip(prices, prices[1:]) if abs(b - a) > 0]
            eff_tick = max(tick, min(diffs)) if diffs else tick

            notionals = [price * qty for price, qty in levels]
            baseline = statistics.median(notionals) if notionals else 0.0
            if baseline <= 0:
                continue

            clusters = []
            current = []
            for level in levels:
                if current and abs(current[-1][0] - level[0]) > eff_tick * WALL_CLUSTER_GAP_TICKS + eff_tick * 1e-6:
                    clusters.append(current)
                    current = []
                current.append(level)
            if current:
                clusters.append(current)

            for cluster in clusters:
                total_qty = sum(qty for _, qty in cluster)
                total_notional = sum(price * qty for price, qty in cluster)
                if total_notional < WALL_MIN_NOTIONAL_USDT:
                    continue
                if total_notional < baseline * WALL_RELATIVE_MULTIPLIER:
                    continue

                weighted_price = (
                    sum(price * price * qty for price, qty in cluster) / total_notional
                )
                low_price = min(price for price, _ in cluster)
                high_price = max(price for price, _ in cluster)
                walls.append(Wall(
                    wall_id=uuid.uuid4().hex,
                    symbol=book.symbol,
                    side=side,
                    low_price=low_price,
                    high_price=high_price,
                    center_price=weighted_price,
                    quantity=total_qty,
                    notional=total_notional,
                    baseline_notional=baseline,
                    strength=total_notional / baseline,
                    first_seen=now,
                    last_seen=now,
                ))
        return walls

from __future__ import annotations

import uuid
from core.models import Wall, Trade
from config import WALL_MATCH_TICKS, WALL_MATCH_PCT


class WallTracker:
    """Tracks wall identity, lifetime, volume changes and trade absorption."""

    def __init__(self):
        self.active: dict[str, list[Wall]] = {}
        self.events: list[tuple[str, Wall, float]] = []

    def update(self, symbol: str, detected: list[Wall], now: float, tick_size: float):
        previous = self.active.get(symbol, [])
        used: set[str] = set()
        current: list[Wall] = []
        events = []

        for candidate in detected:
            matches = [
                wall for wall in previous
                if wall.wall_id not in used
                and wall.side == candidate.side
                and abs(wall.center_price - candidate.center_price)
                    <= max(tick_size * WALL_MATCH_TICKS,
                           candidate.center_price * WALL_MATCH_PCT / 100.0)
            ]
            if matches:
                old = min(matches, key=lambda w: abs(w.center_price - candidate.center_price))
                used.add(old.wall_id)
                candidate.wall_id = old.wall_id
                candidate.first_seen = old.first_seen
                candidate.lifetime = max(0.0, now - old.first_seen)
                candidate.previous_notional = old.notional
                candidate.volume_change = candidate.notional - old.notional
                candidate.absorption_qty = old.absorption_qty
                candidate.absorption_notional = old.absorption_notional
                candidate.absorption_trade_count = old.absorption_trade_count
                candidate.initial_notional = old.initial_notional or old.notional
                candidate.peak_notional = max(old.peak_notional, old.notional, candidate.notional)
                candidate.min_notional_seen = min(
                    value for value in (old.min_notional_seen or old.notional, candidate.notional)
                    if value > 0
                )
                candidate.peak_quantity = max(old.peak_quantity, old.quantity, candidate.quantity)
                candidate.stability_ratio = candidate.min_notional_seen / candidate.peak_notional if candidate.peak_notional else 1.0
                candidate.last_change_ratio = abs(candidate.notional - old.notional) / old.notional if old.notional else 0.0

                # Positive change = newly displayed limit liquidity.
                # Removed liquidity is never counted as replenishment.
                added_liquidity = max(0.0, candidate.notional - old.notional)
                candidate.replenished_notional = (
                    old.replenished_notional + added_liquidity
                )
                candidate.replenish_ratio = (
                    candidate.replenished_notional /
                    max(candidate.peak_notional, candidate.notional, 1.0)
                )

                events.append(("UPDATED", candidate, now))
            else:
                candidate.wall_id = uuid.uuid4().hex
                candidate.first_seen = now
                candidate.lifetime = 0.0
                candidate.peak_notional = candidate.notional
                candidate.min_notional_seen = candidate.notional
                candidate.peak_quantity = candidate.quantity
                candidate.stability_ratio = 1.0
                candidate.last_change_ratio = 0.0
                candidate.initial_notional = candidate.notional
                candidate.replenished_notional = 0.0
                candidate.replenish_ratio = 0.0
                events.append(("APPEARED", candidate, now))
            candidate.last_seen = now
            candidate.active = True
            current.append(candidate)

        for old in previous:
            if old.wall_id not in used:
                old.active = False
                old.lifetime = max(0.0, now - old.first_seen)
                events.append(("DISAPPEARED", old, now))

        self.active[symbol] = current
        self.events.extend(events)
        return current, events

    def apply_trade(self, trade: Trade):
        # A market SELL hitting bids is potential bid-wall absorption.
        # A market BUY lifting asks is potential ask-wall absorption.
        expected_wall_side = "BID" if trade.side == "Sell" else "ASK"
        for wall in self.active.get(trade.symbol, []):
            if wall.side != expected_wall_side:
                continue
            if wall.low_price <= trade.price <= wall.high_price:
                wall.absorption_qty += trade.qty
                wall.absorption_notional += trade.qty * trade.price
                wall.absorption_trade_count += 1

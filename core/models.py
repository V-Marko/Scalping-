from __future__ import annotations
from dataclasses import dataclass, field
from typing import Literal

Side = Literal["Buy", "Sell"]


@dataclass
class Instrument:
    symbol: str
    tick_size: float
    qty_step: float
    min_qty: float
    min_notional: float


@dataclass
class Trade:
    symbol: str
    side: Side
    price: float
    qty: float
    timestamp_ms: int
    trade_id: str


@dataclass
class Wall:
    wall_id: str
    symbol: str
    side: str                 # BID / ASK
    low_price: float
    high_price: float
    center_price: float
    quantity: float
    notional: float
    baseline_notional: float
    strength: float
    first_seen: float
    last_seen: float
    lifetime: float = 0.0
    previous_notional: float = 0.0
    volume_change: float = 0.0
    absorption_qty: float = 0.0
    absorption_notional: float = 0.0
    absorption_trade_count: int = 0
    peak_notional: float = 0.0
    min_notional_seen: float = 0.0
    peak_quantity: float = 0.0
    stability_ratio: float = 1.0
    last_change_ratio: float = 0.0
    initial_notional: float = 0.0
    replenished_notional: float = 0.0
    replenish_ratio: float = 0.0
    active: bool = True

    @property
    def absorption_ratio(self) -> float:
        denominator = max(self.peak_quantity, self.quantity, 1e-12)
        return self.absorption_qty / denominator


@dataclass
class Signal:
    signal_id: str
    wall_id: str
    symbol: str
    side: str                 # LONG / SHORT
    entry_price: float
    take_profit: float
    stop_loss: float
    tick_size: float
    timestamp: float
    wall_strength: float
    wall_lifetime: float
    absorption_ratio: float
    wall_initial_notional: float
    wall_peak_notional: float
    wall_absorption_notional: float
    wall_absorption_qty: float
    entry_spread: float
    spread_pct: float
    expected_fees: float
    expected_slippage: float
    expected_net_profit: float
    wall_distance: float
    wall_distance_pct: float
    reason: str


@dataclass
class BookState:
    symbol: str
    bids: dict[float, float] = field(default_factory=dict)
    asks: dict[float, float] = field(default_factory=dict)
    update_id: int = 0
    seq: int = 0
    timestamp_ms: int = 0
    ready: bool = False
    last_update_time: float = 0.0
    last_price: float = 0.0

    def best_bid(self) -> float:
        return max(self.bids, default=0.0)

    def best_ask(self) -> float:
        return min(self.asks, default=0.0)

    def mid_price(self) -> float:
        bid, ask = self.best_bid(), self.best_ask()
        return (bid + ask) / 2 if bid > 0 and ask > 0 else 0.0

    def spread(self) -> float:
        bid, ask = self.best_bid(), self.best_ask()
        return ask - bid if bid and ask else 0.0

    def is_fresh(self, max_age: float) -> bool:
        import time
        return self.ready and (time.time() - self.last_update_time) <= max_age

    def top_levels(self, side: str, limit: int = 50):
        levels = self.bids if side.upper() == "BID" else self.asks
        return sorted(
            levels.items(),
            key=lambda item: item[0],
            reverse=(side.upper() == "BID")
        )[:limit]

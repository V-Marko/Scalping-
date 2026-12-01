from __future__ import annotations

import logging
import time

from core.models import BookState

log = logging.getLogger("masb.orderbook")


class OrderBook:
    """
    Local top-20 book populated by Binance partial-depth WebSocket messages.

    Each @depth20 event contains the full current top-20 bid and ask arrays.
    Replace both sides atomically; do not apply it as a diff and do not check
    U/u/pu sequence continuity.
    """

    def __init__(self, symbol: str):
        self.state = BookState(symbol=symbol)

    def apply_snapshot(self, data: dict, timestamp_ms: int | None = None) -> None:
        state = self.state
        bids = {
            float(price): float(qty)
            for price, qty in data.get("bids", data.get("b", []))
            if float(qty) > 0
        }
        asks = {
            float(price): float(qty)
            for price, qty in data.get("asks", data.get("a", []))
            if float(qty) > 0
        }

        # Do not expose half-updated or crossed/empty books to the strategy.
        if not bids or not asks:
            state.ready = False
            return

        state.bids = bids
        state.asks = asks
        state.update_id = int(data.get("lastUpdateId", data.get("u", 0)) or 0)
        state.seq = state.update_id
        state.timestamp_ms = int(
            timestamp_ms or data.get("T") or data.get("E") or time.time() * 1000
        )
        state.last_update_time = time.time()
        state.ready = state.best_bid() > 0 and state.best_ask() > state.best_bid()

    def apply_delta(self, data: dict, check_previous: bool = True) -> bool:
        # Compatibility shim for any older internal caller. Binance partial
        # depth messages are snapshots, so they must replace rather than merge.
        self.apply_snapshot(data)
        return self.state.ready

    def apply_message(self, msg_type: str, data: dict, timestamp_ms: int) -> bool:
        self.apply_snapshot(data, timestamp_ms)
        return self.state.ready

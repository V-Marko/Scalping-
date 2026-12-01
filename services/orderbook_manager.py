from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from config import (
    REST_BASE, WS_BASE, RAW_SYMBOLS, DEPTH_LEVELS, DEPTH_STREAM_SPEED,
    REST_CONCURRENCY, RECONNECT_DELAY, BOOK_STALE_SECONDS,
)

log = logging.getLogger("masb.orderbook")


@dataclass
class OrderBook:
    symbol: str
    bids: dict[float, float] = field(default_factory=dict)
    asks: dict[float, float] = field(default_factory=dict)
    last_update_id: int = 0
    updated_at: float = 0.0
    ready: bool = False
    mid_price: float = 0.0

    def apply_snapshot(self, payload: dict[str, Any]) -> None:
        self.bids = {float(p): float(q) for p, q in payload["bids"] if float(q) > 0}
        self.asks = {float(p): float(q) for p, q in payload["asks"] if float(q) > 0}
        self.last_update_id = int(payload["lastUpdateId"])
        self._refresh()

    def apply_diff(self, event: dict[str, Any]) -> None:
        # Binance USD-M Futures depth update: b/a, U/u and pu.
        for price, qty in event.get("b", []):
            p, q = float(price), float(qty)
            if q == 0:
                self.bids.pop(p, None)
            else:
                self.bids[p] = q
        for price, qty in event.get("a", []):
            p, q = float(price), float(qty)
            if q == 0:
                self.asks.pop(p, None)
            else:
                self.asks[p] = q
        self.last_update_id = int(event["u"])
        self._refresh()

    def _refresh(self) -> None:
        best_bid = max(self.bids, default=0.0)
        best_ask = min(self.asks, default=0.0)
        self.mid_price = (best_bid + best_ask) / 2 if best_bid and best_ask else 0.0
        self.updated_at = time.time()
        self.ready = bool(self.mid_price)

    def best(self) -> tuple[float, float]:
        return max(self.bids, default=0.0), min(self.asks, default=0.0)

    def top(self, side: str, count: int = 20) -> list[tuple[float, float]]:
        levels = self.bids if side.lower() == "bid" else self.asks
        return sorted(levels.items(), key=lambda x: x[0], reverse=(side.lower() == "bid"))[:count]

    def is_fresh(self) -> bool:
        return self.ready and time.time() - self.updated_at <= BOOK_STALE_SECONDS


class OrderBookManager:
    def __init__(self) -> None:
        self.books: dict[str, OrderBook] = {}
        self.valid_symbols: list[str] = []
        self._session: aiohttp.ClientSession | None = None
        self._running = False
        self._buffers: dict[str, deque] = defaultdict(lambda: deque(maxlen=5000))
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._ready_event = asyncio.Event()

    async def __aenter__(self):
        timeout = aiohttp.ClientTimeout(
            total=30,
            connect=15
        )

        # Используем стандартный DNS resolver Windows,
        # не зависим от aiodns.
        connector = aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(),
            ttl_dns_cache=300,
            limit=100
        )

        self._session = aiohttp.ClientSession(
            timeout=timeout,
            connector=connector
        )

        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def close(self) -> None:
        self._running = False
        if self._session and not self._session.closed:
            await self._session.close()

    async def _get_json(self, url: str, params: dict | None = None) -> dict:
        assert self._session is not None
        async with self._session.get(url, params=params) as response:
            response.raise_for_status()
            return await response.json()

    async def load_exchange_symbols(self) -> list[str]:
        info = await self._get_json(f"{REST_BASE}/fapi/v1/exchangeInfo")
        available = {
            item["symbol"] for item in info.get("symbols", [])
            if item.get("status") == "TRADING"
            and item.get("quoteAsset") == "USDT"
            and item.get("contractType") == "PERPETUAL"
        }
        # Не передаём Unicode/неподдерживаемые тикеры в URL/WS.
        requested = [s for s in RAW_SYMBOLS if s.isascii() and s in available]
        rejected = [s for s in RAW_SYMBOLS if s not in requested]
        self.valid_symbols = requested
        self.books = {s: OrderBook(s) for s in requested}
        log.info("Binance Futures: доступно %d/%d пар", len(requested), len(RAW_SYMBOLS))
        if rejected:
            log.warning("Не найдены/неподдерживаемы Binance USD-M: %s", ", ".join(rejected))
        return requested

    async def _snapshot(self, symbol: str) -> dict:
        return await self._get_json(
            f"{REST_BASE}/fapi/v1/depth",
            {"symbol": symbol, "limit": DEPTH_LEVELS},
        )


    async def _sync_one(self, symbol: str, semaphore: asyncio.Semaphore) -> None:
        # Snapshot fetch MUST NOT hold the per-symbol lock: incoming diff events
        # need to be buffered while the REST request is in flight.
        try:
            async with semaphore:
                snapshot = await self._snapshot(symbol)
            async with self._locks[symbol]:
                book = self.books[symbol]
                book.ready = False
                book.apply_snapshot(snapshot)
                buffered = list(self._buffers[symbol])
                self._buffers[symbol].clear()

                buffered = [e for e in buffered if int(e["u"]) >= book.last_update_id]
                if buffered:
                    first = buffered[0]
                    if not (int(first["U"]) <= book.last_update_id <= int(first["u"])):
                        book.ready = False
                        setattr(book, "_sync_started", False)
                        asyncio.create_task(self._sync_one(symbol, semaphore))
                        return

                    for index, event in enumerate(buffered):
                        if int(event["u"]) <= book.last_update_id:
                            continue
                        # The first event bridges REST snapshot by U/u.
                        # pu continuity is required only from the next event onward.
                        prev = event.get("pu")
                        if index > 0 and prev is not None and int(prev) != book.last_update_id:
                            book.ready = False
                            setattr(book, "_sync_started", False)
                            asyncio.create_task(self._sync_one(symbol, semaphore))
                            return
                        book.apply_diff(event)

                if book.ready:
                    self._ready_event.set()
                setattr(book, "_sync_started", True)
        except Exception:
            setattr(self.books[symbol], "_sync_started", False)
            log.exception("Snapshot/sync failed for %s", symbol)

    async def _handle_depth(self, event: dict) -> None:
        symbol = event.get("s")
        if symbol not in self.books:
            return
        book = self.books[symbol]
        async with self._locks[symbol]:
            if not book.ready:
                self._buffers[symbol].append(event)
                if not getattr(book, "_sync_started", False):
                    setattr(book, "_sync_started", True)
                    asyncio.create_task(self._sync_one(symbol, self._snapshot_semaphore))
                return

            event_u = int(event["u"])
            if event_u <= book.last_update_id:
                return
            prev = event.get("pu")
            if prev is not None and int(prev) != book.last_update_id:
                book.ready = False
                self._buffers[symbol].append(event)
                setattr(book, "_sync_started", False)
                setattr(book, "_sync_started", True)
                asyncio.create_task(self._sync_one(symbol, self._snapshot_semaphore))
                return
            book.apply_diff(event)

    async def run(self) -> None:
        if not self._session:
            raise RuntimeError("Используй async with OrderBookManager()")
        if not self.valid_symbols:
            await self.load_exchange_symbols()
        if not self.valid_symbols:
            raise RuntimeError("Нет доступных USDT-M perpetual пар из заданного списка")

        self._running = True
        self._snapshot_semaphore = asyncio.Semaphore(REST_CONCURRENCY)
        streams = "/".join(
            f"{symbol.lower()}@depth@{DEPTH_STREAM_SPEED}" for symbol in self.valid_symbols
        )
        ws_url = WS_BASE + streams

        # REST snapshot делаем после запуска WS, чтобы не потерять изменения.
        while self._running:
            try:
                async with self._session.ws_connect(
                    ws_url, heartbeat=30, receive_timeout=60, max_msg_size=0
                ) as ws:
                    log.info("WebSocket connected: %d streams", len(self.valid_symbols))
                    for symbol in self.valid_symbols:
                        setattr(self.books[symbol], "_sync_started", True)
                        self.books[symbol].ready = False
                        self._buffers[symbol].clear()
                        asyncio.create_task(self._sync_one(symbol, self._snapshot_semaphore))

                    async for msg in ws:
                        if not self._running:
                            break
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                payload = json.loads(msg.data)
                                event = payload.get("data", payload)
                                if event.get("e") == "depthUpdate":
                                    await self._handle_depth(event)
                            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                                log.exception("Bad depth message")
                        elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                            break
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Order book WebSocket disconnected")
            if self._running:
                log.warning("Reconnect in %s sec", RECONNECT_DELAY)
                await asyncio.sleep(RECONNECT_DELAY)

    def get_book(self, symbol: str) -> OrderBook | None:
        return self.books.get(symbol)

    def status(self) -> dict[str, int]:
        ready = sum(1 for b in self.books.values() if b.is_fresh())
        return {"ready": ready, "total": len(self.books)}

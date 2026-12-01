from __future__ import annotations

import asyncio
import json
import logging
import time
from decimal import Decimal
from typing import Awaitable, Callable

import aiohttp

from config import (
    WS_PUBLIC_BASE,
    WS_MARKET_BASE,
    SYMBOLS,
    ORDERBOOK_DEPTH,
    WS_UPDATE_SPEED,
    RECONNECT_DELAY_SECONDS,
)
from core.models import Instrument, Trade
from strategy.orderbook import OrderBook

log = logging.getLogger("masb.market_data")

BookCallback = Callable[[str, dict, str, int, int], Awaitable[None]]
TradeCallback = Callable[[Trade], Awaitable[None]]


class BinanceMarketData:
    """
    Binance USDⓈ-M public data using WebSocket only.

    Order book: partial depth stream (@depth20@100ms).
    Every depth event contains a complete top-20 snapshot, so it REPLACES
    the local book. No REST snapshot, diff buffering, or U/u/pu bridge.
    Trades: @aggTrade on the regular market-data endpoint.

    No API key, private endpoint, database, or real-order method is used.
    """

    def __init__(self, symbols=None):
        requested = [str(s).upper().strip() for s in (symbols or SYMBOLS)]
        self.symbols = [s for s in requested if s.isascii() and s]
        rejected = [s for s in requested if not s.isascii()]
        if rejected:
            log.warning("Skipping non-ASCII symbols (not valid Binance symbols): %s",
                        ", ".join(rejected))

        self.instruments: dict[str, Instrument] = {}
        self.orderbooks = {symbol: OrderBook(symbol) for symbol in self.symbols}
        self.session: aiohttp.ClientSession | None = None
        self.running = False
        self.on_book: BookCallback | None = None
        self.on_trade: TradeCallback | None = None
        self._request_id = 1

    async def __aenter__(self):
        timeout = aiohttp.ClientTimeout(total=None, connect=20, sock_read=None)
        # ThreadedResolver = системный DNS Windows (aiodns/c-ares иногда его не видит)
        connector = aiohttp.TCPConnector(ttl_dns_cache=300, limit=20,
                                         resolver=aiohttp.ThreadedResolver())
        self.session = aiohttp.ClientSession(timeout=timeout, connector=connector)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def close(self):
        self.running = False
        if self.session and not self.session.closed:
            await self.session.close()
        self.session = None

    async def load_instruments(self):
        """
        No REST metadata is requested. Tick size is estimated from the
        decimal precision of the first received book price; it is used only
        by the demo analytics, never to submit exchange orders.
        """
        self.instruments = {
            symbol: Instrument(
                symbol=symbol,
                tick_size=0.0,
                qty_step=0.0,
                min_qty=0.0,
                min_notional=0.0,
            )
            for symbol in self.symbols
        }
        if not self.symbols:
            raise RuntimeError("No ASCII symbols configured for Binance WebSocket")
        log.info("Configured %d symbols for WebSocket-only market data", len(self.symbols))
        return self.instruments

    @staticmethod
    def _infer_tick_size(price_text: str) -> float:
        try:
            exponent = Decimal(str(price_text)).as_tuple().exponent
            return float(Decimal(1).scaleb(exponent))
        except Exception:
            return 0.0

    async def _notify_book(self, symbol: str, event: dict):
        if not self.on_book:
            return
        update_id = int(event.get("u", 0))
        await self.on_book(symbol, event, "snapshot", update_id, update_id)

    async def _handle_depth(self, event: dict):
        symbol = str(event.get("s", "")).upper()
        if symbol not in self.orderbooks:
            return
        bids = event.get("b")
        asks = event.get("a")
        if not isinstance(bids, list) or not isinstance(asks, list):
            return
        if not bids or not asks:
            return

        book = self.orderbooks[symbol]
        # A partial-depth message is a complete top-N image, not a delta.
        book.apply_snapshot({
            "lastUpdateId": event.get("u", 0),
            "bids": bids,
            "asks": asks,
            "T": event.get("T") or event.get("E"),
        })

        instrument = self.instruments.get(symbol)
        if instrument and instrument.tick_size <= 0:
            sample_price = bids[0][0] if bids else asks[0][0]
            instrument.tick_size = self._infer_tick_size(sample_price)

        await self._notify_book(symbol, event)

    async def _handle_market(self, event: dict):
        if event.get("e") != "aggTrade":
            return
        symbol = str(event.get("s", "")).upper()
        if symbol not in self.orderbooks:
            return

        # m=true means buyer was maker, therefore aggressor was SELL.
        side = "Sell" if bool(event.get("m")) else "Buy"
        trade = Trade(
            symbol=symbol,
            side=side,
            price=float(event["p"]),
            qty=float(event["q"]),
            timestamp_ms=int(event.get("T") or event.get("E") or time.time() * 1000),
            trade_id=str(event.get("a", "")),
        )
        self.orderbooks[symbol].state.last_price = trade.price
        if self.on_trade:
            await self.on_trade(trade)

    async def _subscribe(self, ws, streams: list[str]):
        # Subscribe one stream per request: a single unsupported contract
        # cannot invalidate subscriptions for the other symbols. 0.12 sec
        # keeps client->server control traffic below Binance's message limit.
        for stream in streams:
            request_id = self._request_id
            self._request_id += 1
            await ws.send_json({
                "method": "SUBSCRIBE",
                "params": [stream],
                "id": request_id,
            })
            await asyncio.sleep(0.12)

    async def _stream_loop(self, endpoint: str, streams: list[str], handler, label: str):
        if not self.session:
            raise RuntimeError("Use async with BinanceMarketData()")

        while self.running:
            try:
                async with self.session.ws_connect(
                    endpoint,
                    heartbeat=20,
                    receive_timeout=75,
                    max_msg_size=0,
                ) as ws:
                    log.info("Connected: Binance %s WebSocket", label)
                    await self._subscribe(ws, streams)
                    log.info("Requested %d %s streams", len(streams), label)

                    async for msg in ws:
                        if not self.running:
                            break
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                payload = json.loads(msg.data)
                                # Combined-stream messages wrap the event in "data".
                                if isinstance(payload, dict) and "code" in payload:
                                    log.warning("Binance %s subscription response: %s",
                                                label, payload)
                                    continue
                                event = payload.get("data", payload) if isinstance(payload, dict) else {}
                                if isinstance(event, dict) and event.get("e"):
                                    await handler(event)
                            except (json.JSONDecodeError, TypeError, ValueError, KeyError):
                                log.exception("Invalid Binance %s WebSocket message", label)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break

            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Binance %s WebSocket disconnected", label)

            if self.running:
                if label == "public-depth":
                    for book in self.orderbooks.values():
                        book.state.ready = False
                log.warning("%s WebSocket reconnecting in %s seconds",
                            label, RECONNECT_DELAY_SECONDS)
                await asyncio.sleep(RECONNECT_DELAY_SECONDS)

    async def run(self):
        if not self.session:
            raise RuntimeError("Use async with BinanceMarketData()")
        if not self.instruments:
            await self.load_instruments()

        self.running = True
        depth_streams = [
            f"{symbol.lower()}@depth{ORDERBOOK_DEPTH}@{WS_UPDATE_SPEED}"
            for symbol in self.symbols
        ]
        trade_streams = [f"{symbol.lower()}@aggTrade" for symbol in self.symbols]

        tasks = [
            asyncio.create_task(
                self._stream_loop(WS_PUBLIC_BASE, depth_streams,
                                  self._handle_depth, "public-depth"),
                name="binance-depth-ws",
            ),
            asyncio.create_task(
                self._stream_loop(WS_MARKET_BASE, trade_streams,
                                  self._handle_market, "market-trades"),
                name="binance-trades-ws",
            ),
        ]
        try:
            await asyncio.gather(*tasks)
        finally:
            self.running = False
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
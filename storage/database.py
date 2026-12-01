from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
import aiosqlite

from config import DATABASE_PATH
from core.models import Trade, Wall, Signal, BookState


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS instruments (
    symbol TEXT PRIMARY KEY,
    tick_size REAL NOT NULL,
    qty_step REAL NOT NULL,
    min_qty REAL NOT NULL,
    min_notional REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS orderbook_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    symbol TEXT NOT NULL,
    price REAL NOT NULL,
    quantity REAL NOT NULL,
    side TEXT NOT NULL,
    update_id INTEGER,
    seq INTEGER,
    event_type TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_book_events_symbol_ts
ON orderbook_events(symbol, ts);

CREATE TABLE IF NOT EXISTS orderbook_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    symbol TEXT NOT NULL,
    update_id INTEGER,
    seq INTEGER,
    bids_json TEXT NOT NULL,
    asks_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_symbol_ts
ON orderbook_snapshots(symbol, ts);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    symbol TEXT NOT NULL,
    trade_id TEXT NOT NULL,
    side TEXT NOT NULL,
    price REAL NOT NULL,
    quantity REAL NOT NULL,
    UNIQUE(symbol, trade_id)
);
CREATE INDEX IF NOT EXISTS idx_trades_symbol_ts ON trades(symbol, ts);

CREATE TABLE IF NOT EXISTS walls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    wall_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    event TEXT NOT NULL,
    side TEXT NOT NULL,
    low_price REAL NOT NULL,
    high_price REAL NOT NULL,
    center_price REAL NOT NULL,
    quantity REAL NOT NULL,
    notional REAL NOT NULL,
    strength REAL NOT NULL,
    lifetime REAL NOT NULL,
    volume_change REAL NOT NULL,
    absorption_qty REAL NOT NULL,
    absorption_notional REAL NOT NULL,
    price_before REAL NOT NULL DEFAULT 0,
    price_after REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_walls_symbol_ts ON walls(symbol, ts);

CREATE TABLE IF NOT EXISTS market_ticks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    symbol TEXT NOT NULL,
    mid REAL NOT NULL,
    bid REAL NOT NULL,
    ask REAL NOT NULL,
    update_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_market_ticks_symbol_ts
ON market_ticks(symbol, ts);

CREATE TABLE IF NOT EXISTS signals (
    signal_id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    wall_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    entry REAL NOT NULL,
    tp REAL NOT NULL,
    sl REAL NOT NULL,
    tick_size REAL NOT NULL,
    wall_strength REAL NOT NULL,
    wall_lifetime REAL NOT NULL,
    absorption_ratio REAL NOT NULL,
    reason TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path | str = DATABASE_PATH):
        self.path = str(path)
        self.db: aiosqlite.Connection | None = None

    async def open(self):
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        # Lightweight migration for trade-analysis fields added after the initial schema.
        cursor = await self.db.execute("PRAGMA table_info(signals)")
        existing = {row[1] for row in await cursor.fetchall()}
        await cursor.close()
        for name, ddl in (
            ("wall_initial_notional", "ALTER TABLE signals ADD COLUMN wall_initial_notional REAL NOT NULL DEFAULT 0"),
            ("wall_peak_notional", "ALTER TABLE signals ADD COLUMN wall_peak_notional REAL NOT NULL DEFAULT 0"),
            ("wall_absorption_notional", "ALTER TABLE signals ADD COLUMN wall_absorption_notional REAL NOT NULL DEFAULT 0"),
            ("wall_absorption_qty", "ALTER TABLE signals ADD COLUMN wall_absorption_qty REAL NOT NULL DEFAULT 0"),
            ("entry_spread", "ALTER TABLE signals ADD COLUMN entry_spread REAL NOT NULL DEFAULT 0"),
            ("wall_distance", "ALTER TABLE signals ADD COLUMN wall_distance REAL NOT NULL DEFAULT 0"),
            ("wall_distance_pct", "ALTER TABLE signals ADD COLUMN wall_distance_pct REAL NOT NULL DEFAULT 0"),
            ("spread_pct", "ALTER TABLE signals ADD COLUMN spread_pct REAL NOT NULL DEFAULT 0"),
            ("expected_fees", "ALTER TABLE signals ADD COLUMN expected_fees REAL NOT NULL DEFAULT 0"),
            ("expected_slippage", "ALTER TABLE signals ADD COLUMN expected_slippage REAL NOT NULL DEFAULT 0"),
            ("expected_net_profit", "ALTER TABLE signals ADD COLUMN expected_net_profit REAL NOT NULL DEFAULT 0"),
        ):
            if name not in existing:
                await self.db.execute(ddl)
        await self.db.commit()
        return self

    async def close(self):
        if self.db:
            await self.db.commit()
            await self.db.close()
            self.db = None

    async def commit(self):
        if self.db:
            await self.db.commit()

    async def __aenter__(self):
        return await self.open()

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def save_instrument(self, item):
        await self.db.execute(
            """INSERT OR REPLACE INTO instruments
            VALUES (?, ?, ?, ?, ?, ?)""",
            (item.symbol, item.tick_size, item.qty_step, item.min_qty,
             item.min_notional, time.time())
        )
        await self.db.commit()

    async def save_book_message(self, symbol, data, msg_type, update_id, seq):
        now = time.time()
        rows = []
        for side, key in (("BID", "b"), ("ASK", "a")):
            for price, qty in data.get(key, []):
                rows.append((now, symbol, float(price), float(qty), side,
                             update_id, seq, msg_type.upper()))
        if rows:
            await self.db.executemany(
                """INSERT INTO orderbook_events
                (ts,symbol,price,quantity,side,update_id,seq,event_type)
                VALUES (?,?,?,?,?,?,?,?)""", rows
            )

    async def save_snapshot(self, book: BookState):
        await self.db.execute(
            """INSERT INTO orderbook_snapshots
            (ts,symbol,update_id,seq,bids_json,asks_json)
            VALUES (?,?,?,?,?,?)""",
            (time.time(), book.symbol, book.update_id, book.seq,
             json.dumps(book.top_levels("BID", 50)),
             json.dumps(book.top_levels("ASK", 50)))
        )

    async def save_market_tick(self, book: BookState):
        await self.db.execute(
            """INSERT INTO market_ticks (ts,symbol,mid,bid,ask,update_id)
            VALUES (?,?,?,?,?,?)""",
            (time.time(), book.symbol, book.mid_price(), book.best_bid(),
             book.best_ask(), book.update_id)
        )

    async def save_trade(self, trade: Trade):
        await self.db.execute(
            """INSERT OR IGNORE INTO trades
            (ts,symbol,trade_id,side,price,quantity)
            VALUES (?,?,?,?,?,?)""",
            (trade.timestamp_ms / 1000, trade.symbol, trade.trade_id,
             trade.side, trade.price, trade.qty)
        )

    async def save_wall_event(
        self, event: str, wall: Wall, ts: float,
        price_before: float = 0.0, price_after: float = 0.0
    ):
        await self.db.execute(
            """INSERT INTO walls
            (ts,wall_id,symbol,event,side,low_price,high_price,center_price,
             quantity,notional,strength,lifetime,volume_change,
             absorption_qty,absorption_notional,price_before,price_after)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ts, wall.wall_id, wall.symbol, event, wall.side, wall.low_price,
             wall.high_price, wall.center_price, wall.quantity, wall.notional,
             wall.strength, wall.lifetime, wall.volume_change,
             wall.absorption_qty, wall.absorption_notional,
             price_before, price_after)
        )

    async def save_signal(self, signal: Signal):
        await self.db.execute(
            """INSERT OR IGNORE INTO signals
            (signal_id,ts,wall_id,symbol,side,entry,tp,sl,tick_size,
             wall_strength,wall_lifetime,absorption_ratio,reason,
             wall_initial_notional,wall_peak_notional,wall_absorption_notional,
             wall_absorption_qty,entry_spread,wall_distance,wall_distance_pct,
             spread_pct,expected_fees,expected_slippage,expected_net_profit)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (signal.signal_id, signal.timestamp, signal.wall_id, signal.symbol,
             signal.side, signal.entry_price, signal.take_profit,
             signal.stop_loss, signal.tick_size, signal.wall_strength,
             signal.wall_lifetime, signal.absorption_ratio, signal.reason,
             signal.wall_initial_notional, signal.wall_peak_notional,
             signal.wall_absorption_notional, signal.wall_absorption_qty,
             signal.entry_spread, signal.wall_distance, signal.wall_distance_pct,
             signal.spread_pct, signal.expected_fees,
             signal.expected_slippage, signal.expected_net_profit)
        )

    async def fetch_all(self, query: str, params=()):
        cursor = await self.db.execute(query, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

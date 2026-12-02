from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import time

from config import (SYMBOLS, LOG_PATH, DASHBOARD_REFRESH_SECONDS, STATE_PATH, STATE_WRITE_SECONDS,
                    TRADES_HISTORY_PATH, TIME_STATE_PATH, TIME_TRADES_HISTORY_PATH)
from core.market_data import BinanceMarketData
from strategy.wall_detector import WallDetector
from strategy.wall_tracker import WallTracker
from strategy.signal_engine import SignalEngine
from strategy.risk_manager import RiskManager
from strategy.demo_trader import DemoTrader
from strategy.momentum_breakout import MomentumBreakout
from analytics.dashboard import Dashboard
from storage.database import Database


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8")],  # консоль занята дашбордом
    )


async def run():
    setup_logging()
    log = logging.getLogger("MASB")
    detector = WallDetector()
    tracker = WallTracker()
    risk = RiskManager()
    engine = SignalEngine(risk)
    # Both strategies share this one market-data connection and signal engine.
    # Their balances, open positions, exits and histories remain independent.
    trader = DemoTrader()
    time_trader = DemoTrader(
        time_exit=True,
        history_path=TIME_TRADES_HISTORY_PATH,
        state_path=TIME_STATE_PATH,
    )
    momentum = MomentumBreakout()
    dashboard = Dashboard(SYMBOLS, trader)
    stop_event = asyncio.Event()
    last_mid_by_symbol = {}

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass

    async with Database() as db:
      async with BinanceMarketData(SYMBOLS) as market:
        await market.load_instruments()
        for item in market.instruments.values():
            await db.save_instrument(item)
        await db.commit()
        dashboard.symbols = list(market.instruments)

        async def on_book(symbol, data, msg_type, update_id, seq):
            book = market.orderbooks[symbol]
            if not book.state.ready:
                return
            state = book.state
            now = time.time()
            instrument = market.instruments[symbol]
            detected = detector.detect(state, instrument, now)
            active_walls, events = tracker.update(symbol, detected, now, instrument.tick_size)
            for event_name, wall, _ in events:
                if event_name in ("APPEARED", "DISAPPEARED"):
                    log.info("WALL %s | %s %s | price=%g | notional=$%s",
                             event_name, symbol, wall.side, wall.center_price, f"{wall.notional:,.0f}")

            trader.update_wall_context(symbol, active_walls, events)
            time_trader.update_wall_context(symbol, active_walls, events)
            # Досрочный выход time-стратегии: стенка исчезла/ослабла или цена её пробила.
            time_trader.check_wall_exit(symbol, state.mid_price(), instrument.tick_size)
            # Independent Momentum Breakout: M5 levels + trade flow + depth confirmation.
            momentum_signal = momentum.evaluate(state, instrument, now)
            if momentum_signal:
                momentum.open_signal(momentum_signal)

            signals = engine.evaluate(state, instrument, active_walls, now)
            for item in signals:
                wall_for_signal = next((w for w in active_walls if w.wall_id == item.wall_id), None)
                item.entry_spread = state.spread()
                item.spread_pct = state.spread() / state.mid_price() * 100.0 if state.mid_price() > 0 else 0.0
                if wall_for_signal is not None:
                    item.wall_distance = abs(item.entry_price - wall_for_signal.center_price)
                    item.wall_distance_pct = (item.wall_distance / item.entry_price * 100.0) if item.entry_price > 0 else 0.0
                opened_standard = trader.open_from_signal(item, wall_for_signal)
                opened_timed = time_trader.open_from_signal(item, wall_for_signal)
                if opened_standard or opened_timed:
                    await db.save_signal(item)
                    log.warning("DEMO SIGNAL | %s %s | entry=%g | standard=%s timed=%s | %s",
                                item.symbol, item.side, item.entry_price,
                                opened_standard, opened_timed, item.reason)
            if signals:
                await db.commit()

            dashboard.update(state, active_walls)
            last_mid_by_symbol[symbol] = state.mid_price()

        async def on_trade(trade):
            momentum.on_trade(trade)
            tracker.apply_trade(trade)
            engine.on_price(
                trade.symbol,
                trade.price,
                trade.timestamp_ms / 1000.0,
            )
            await db.save_trade(trade)
            instrument = market.instruments.get(trade.symbol)
            tick = instrument.tick_size if instrument else 0.0
            last_mid_by_symbol[trade.symbol] = trade.price
            trader.on_price(trade.symbol, trade.price, tick)
            time_trader.on_price(trade.symbol, trade.price, tick)
            momentum.on_price(trade.symbol, trade.price, tick, trade.timestamp_ms / 1000.0)

        market.on_book = on_book
        market.on_trade = on_trade

        async def draw_loop():
            while not stop_event.is_set():
                dashboard.render()
                await asyncio.sleep(DASHBOARD_REFRESH_SECONDS)

        def write_one_state(path, active_trader):
            tmp = str(path) + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(active_trader.snapshot(last_mid_by_symbol), f)
                os.replace(tmp, path)
            except OSError:
                pass  # Windows: если файл занят, повторим на следующем цикле

        def write_state():
            write_one_state(STATE_PATH, trader)
            write_one_state(TIME_STATE_PATH, time_trader)

        async def time_exit_loop():
            # Отдельная частая проверка: не зависит от интервала сохранения состояния.
            # Само решение о выходе принимается не чаще одного раза в секунду.
            while not stop_event.is_set():
                tick_sizes = {
                    symbol: item.tick_size for symbol, item in market.instruments.items()
                }
                time_trader.check_time_exits(last_mid_by_symbol, tick_sizes)
                await asyncio.sleep(0.1)

        async def state_loop():
            while not stop_event.is_set():
                write_state()
                await db.commit()
                await asyncio.sleep(STATE_WRITE_SECONDS)

        ws_task = asyncio.create_task(market.run(), name="binance-public-market-data")
        ui_task = asyncio.create_task(draw_loop(), name="terminal-orderbook-dashboard")
        stop_task = asyncio.create_task(stop_event.wait(), name="shutdown-waiter")
        state_task = asyncio.create_task(state_loop(), name="state-writer")
        time_exit_task = asyncio.create_task(time_exit_loop(), name="time-position-exits")
        try:
            done, pending = await asyncio.wait([ws_task, ui_task, stop_task], return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if task is not stop_task:
                    task.result()
        finally:
            stop_event.set()
            for task in (ws_task, ui_task, stop_task, state_task, time_exit_task):
                task.cancel()
            await asyncio.gather(ws_task, ui_task, stop_task, state_task, time_exit_task, return_exceptions=True)
            write_state()
            log.info("MASB demo stopped")


if __name__ == "__main__":
    if "--reset" in sys.argv:
        from reset import reset_trades, bot_looks_running
        if bot_looks_running():
            print("Другой экземпляр бота, похоже, уже запущен. Останови его и повтори.")
            sys.exit(1)
        reset_trades(archive="--archive" in sys.argv)
        print("DEMO-трейды сброшены, стартуем с чистого баланса.")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Stopped.")
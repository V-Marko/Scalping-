from __future__ import annotations
from dataclasses import dataclass, asdict, field
import json
import os
import time
from pathlib import Path

from config import (
    DEMO_START_BALANCE_USDT, DEMO_MARGIN_USDT, DEMO_LEVERAGE,
    TAKER_FEE_RATE, SLIPPAGE_TICKS_PER_SIDE, TRADES_HISTORY_PATH, STATE_PATH,
    TIME_CHECK_INTERVAL_SEC, TIME_MAX_HOLD_SEC, TIME_MIN_NET_USDT,
    TIME_WALL_MIN_KEEP_RATIO, TIME_WALL_BREAK_TICKS,
    MAX_WALL_RAPID_DROP, MIN_WALL_REPLENISH_RATIO,
)
from core.models import Signal


@dataclass
class DemoPosition:
    symbol: str
    side: str
    entry: float
    quantity: float
    take_profit: float
    stop_loss: float
    opened_at: float
    entry_fee: float
    signal_id: str
    wall_id: str
    wall_initial_notional: float
    wall_peak_notional: float
    wall_lifetime: float
    wall_absorption_notional: float
    wall_absorption_qty: float
    entry_spread: float
    spread_pct: float
    expected_fees: float
    expected_slippage: float
    expected_net_profit: float
    wall_distance: float
    wall_distance_pct: float
    # --- контекст стенки для выхода по состоянию стакана (time-стратегия) ---
    entry_reason: str = ""            # почему вошли (текст сигнала)
    wall_side: str = ""               # BID / ASK
    wall_low: float = 0.0             # границы зоны стенки (обновляются каждое обновление стакана)
    wall_high: float = 0.0
    wall_center: float = 0.0
    wall_notional: float = 0.0        # текущий объём стенки, USDT
    wall_prev_notional: float = 0.0   # объём на предыдущем обновлении (для резкого падения)
    wall_replenish_ratio: float = 0.0
    wall_alive: bool = True           # False после события DISAPPEARED
    last_check_price: float = 0.0     # цена на прошлой контрольной проверке
    decision_log: list = field(default_factory=list)  # журнал решений по позиции


class DemoTrader:
    """In-memory paper trading only. No API keys or real orders."""
    def __init__(self, *, time_exit: bool = False, history_path=None, state_path=None):
        self.time_exit = time_exit
        self.time_check_interval = TIME_CHECK_INTERVAL_SEC
        self.time_max_hold = TIME_MAX_HOLD_SEC
        self.time_min_net = TIME_MIN_NET_USDT
        self.history_path = Path(history_path or TRADES_HISTORY_PATH)
        self.state_path = Path(state_path or STATE_PATH)
        self.balance = DEMO_START_BALANCE_USDT
        self.start_balance = DEMO_START_BALANCE_USDT
        self.positions: dict[str, DemoPosition] = {}
        self.closed_trades: list[dict] = self._load_trade_history()
        self.last_events: list[str] = []
        self.event_history: list[dict] = []
        self._last_time_check: dict[str, int] = {}
        self._tick_sizes: dict[str, float] = {}   # последний известный тик по монете (для NET в snapshot)

    def open_from_signal(self, signal: Signal, wall=None):
        if signal.symbol in self.positions:
            return False
        notional = DEMO_MARGIN_USDT * DEMO_LEVERAGE
        qty = notional / signal.entry_price
        fee = notional * TAKER_FEE_RATE
        self.balance -= fee
        self._last_time_check.pop(signal.symbol, None)
        self.positions[signal.symbol] = DemoPosition(
            symbol=signal.symbol, side=signal.side, entry=signal.entry_price,
            quantity=qty, take_profit=signal.take_profit, stop_loss=signal.stop_loss,
            opened_at=time.time(), entry_fee=fee, signal_id=signal.signal_id,
            wall_id=signal.wall_id,
            wall_initial_notional=signal.wall_initial_notional,
            wall_peak_notional=signal.wall_peak_notional,
            wall_lifetime=signal.wall_lifetime,
            wall_absorption_notional=signal.wall_absorption_notional,
            wall_absorption_qty=signal.wall_absorption_qty,
            entry_spread=signal.entry_spread,
            spread_pct=signal.spread_pct,
            expected_fees=signal.expected_fees,
            expected_slippage=signal.expected_slippage,
            expected_net_profit=signal.expected_net_profit,
            wall_distance=signal.wall_distance,
            wall_distance_pct=signal.wall_distance_pct,
            entry_reason=signal.reason,
            wall_side="BID" if signal.side == "LONG" else "ASK",
            last_check_price=signal.entry_price,
        )
        new_pos = self.positions[signal.symbol]
        if wall is not None:
            new_pos.wall_side = wall.side
            new_pos.wall_low, new_pos.wall_high = wall.low_price, wall.high_price
            new_pos.wall_center = wall.center_price
            new_pos.wall_notional = new_pos.wall_prev_notional = wall.notional
            new_pos.wall_replenish_ratio = wall.replenish_ratio
        new_pos.decision_log.append({
            "t": 0.0, "decision": "OPEN", "price": signal.entry_price,
            "note": f"Вход {signal.side}: {signal.reason}",
        })
        self.last_events.append(
            f"DEMO OPEN {signal.side} {signal.symbol} @ {signal.entry_price:g} | "
            f"TP {signal.take_profit:g} | SL {signal.stop_loss:g} | spread {signal.spread_pct:.5f}% | expected net {signal.expected_net_profit:+.6f} USDT"
        )
        self.last_events = self.last_events[-8:]
        self._log_event("OPEN", self.last_events[-1])
        return True

    def update_wall_context(self, symbol: str, active_walls, events=None):
        """Keep wall statistics attached to an open demo position."""
        pos = self.positions.get(symbol)
        if not pos:
            return
        for wall in active_walls or []:
            if wall.wall_id != pos.wall_id:
                continue
            pos.wall_peak_notional = max(pos.wall_peak_notional, wall.peak_notional, wall.notional)
            pos.wall_lifetime = max(pos.wall_lifetime, wall.lifetime)
            pos.wall_absorption_notional = wall.absorption_notional
            pos.wall_absorption_qty = wall.absorption_qty
            # состояние стенки «прямо сейчас» — по нему принимается решение о досрочном выходе
            pos.wall_prev_notional = pos.wall_notional or wall.notional
            pos.wall_notional = wall.notional
            pos.wall_side = wall.side
            pos.wall_low, pos.wall_high, pos.wall_center = wall.low_price, wall.high_price, wall.center_price
            pos.wall_replenish_ratio = wall.replenish_ratio
            pos.wall_alive = True
            return
        for event_name, wall, _ in events or []:
            if event_name == "DISAPPEARED" and wall.wall_id == pos.wall_id:
                pos.wall_peak_notional = max(pos.wall_peak_notional, wall.peak_notional, wall.notional)
                pos.wall_lifetime = max(pos.wall_lifetime, wall.lifetime)
                pos.wall_absorption_notional = wall.absorption_notional
                pos.wall_absorption_qty = wall.absorption_qty
                pos.wall_alive = False

    # ------------------------------------------------------------------
    # Состояние стенки / реакция цены (для time-стратегии и для объяснений в истории)
    # ------------------------------------------------------------------
    def _wall_text(self, pos: DemoPosition) -> str:
        if not pos.wall_alive:
            return (f"стенка {pos.wall_side} исчезла из стакана "
                    f"(пик была ${pos.wall_peak_notional:,.0f})")
        peak = max(pos.wall_peak_notional, pos.wall_notional, 1.0)
        return (f"стенка {pos.wall_side} ${pos.wall_notional:,.0f} "
                f"({pos.wall_notional / peak:.0%} от пика ${peak:,.0f}), "
                f"пополнение {pos.wall_replenish_ratio:.1%}")

    def _price_reacting(self, pos: DemoPosition, price: float) -> bool:
        """Цена идёт в сторону позиции относительно прошлой контрольной проверки."""
        ref = pos.last_check_price or pos.entry
        return price > ref if pos.side == "LONG" else price < ref

    def _wall_broken(self, pos: DemoPosition, price: float, tick_size: float) -> bool:
        """Цена ушла за дальний край стенки: LONG - ниже bid-зоны, SHORT - выше ask-зоны."""
        if pos.wall_low <= 0 or pos.wall_high <= 0:
            return False
        buf = tick_size * TIME_WALL_BREAK_TICKS
        if pos.side == "LONG":
            return price <= pos.wall_low - buf
        return price >= pos.wall_high + buf

    @staticmethod
    def _loss_limit_hit(pos: DemoPosition, price: float) -> bool:
        if pos.stop_loss <= 0:
            return False
        return price <= pos.stop_loss if pos.side == "LONG" else price >= pos.stop_loss

    def _wall_weakness(self, pos: DemoPosition) -> str | None:
        """Возвращает причину, если стенка исчезла или сильно уменьшилась, иначе None."""
        if not pos.wall_alive:
            return "WALL_GONE"
        peak = max(pos.wall_peak_notional, pos.wall_notional, 1.0)
        if pos.wall_notional < peak * TIME_WALL_MIN_KEEP_RATIO:
            return "WALL_WEAK"
        prev = pos.wall_prev_notional
        if prev > 0 and (prev - pos.wall_notional) / prev > MAX_WALL_RAPID_DROP:
            return "WALL_WEAK"
        return None

    def check_wall_exit(self, symbol: str, price: float, tick_size: float = 0.0):
        """
        Вызывается на каждом обновлении стакана (только time-стратегия).
        Выходит досрочно, если стенка исчезла / сильно уменьшилась или цена пробила её.
        """
        if not self.time_exit:
            return
        pos = self.positions.get(symbol)
        if not pos or price <= 0:
            return
        weak = self._wall_weakness(pos)
        if weak == "WALL_GONE":
            self._close_position(symbol, price, tick_size, weak, self._explain_exit(pos, price, tick_size, weak))
        elif weak == "WALL_WEAK":
            self._close_position(symbol, price, tick_size, weak, self._explain_exit(pos, price, tick_size, weak))
        elif self._wall_broken(pos, price, tick_size):
            self._close_position(symbol, price, tick_size, "WALL_BREAK",
                                 self._explain_exit(pos, price, tick_size, "WALL_BREAK"))

    def _explain_exit(self, pos: DemoPosition, price: float, tick_size: float, reason: str) -> str:
        """Человекочитаемое объяснение: почему позиция закрыта именно сейчас."""
        net, _ = self._net_if_closed(pos, price, tick_size)
        elapsed = time.time() - pos.opened_at
        tail = f"Чистый PnL на момент выхода {net:+.4f} USDT, удержание {elapsed:.1f}с."
        wall = self._wall_text(pos)
        if reason == "WALL_GONE":
            return (f"Стенка, на которой строился вход, исчезла из стакана ({wall}). "
                    f"Основание сделки пропало — выходим досрочно, не ждём {self.time_max_hold:g}с. {tail}")
        if reason == "WALL_WEAK":
            peak = max(pos.wall_peak_notional, pos.wall_notional, 1.0)
            prev = pos.wall_prev_notional
            drop = (prev - pos.wall_notional) / prev if prev > 0 else 0.0
            return (f"Стенка сильно уменьшилась: сейчас ${pos.wall_notional:,.0f} = "
                    f"{pos.wall_notional / peak:.0%} от пика (порог {TIME_WALL_MIN_KEEP_RATIO:.0%}), "
                    f"падение за последнее обновление {drop:.0%} (порог {MAX_WALL_RAPID_DROP:.0%}). "
                    f"Защита ослабла — закрываем. {tail}")
        if reason == "WALL_BREAK":
            edge = pos.wall_low if pos.side == "LONG" else pos.wall_high
            way = "ниже" if pos.side == "LONG" else "выше"
            return (f"Цена {price:g} пробила стенку: она ушла {way} края зоны {edge:g}. "
                    f"Стенка не удержала цену — закрываем, не дожидаясь TIME_STOP. {tail}")
        if reason == "LOSS_LIMIT":
            return (f"Цена {price:g} достигла лимита убытка {pos.stop_loss:g} — немедленный выход. "
                    f"Состояние: {wall}. {tail}")
        return tail

    def _net_if_closed(self, pos: DemoPosition, price: float, tick_size: float = 0.0) -> tuple[float, float]:
        """Estimate net PnL after entry/exit fees and adverse exit slippage."""
        exit_price = (
            price - tick_size * SLIPPAGE_TICKS_PER_SIDE
            if pos.side == "LONG"
            else price + tick_size * SLIPPAGE_TICKS_PER_SIDE
        )
        gross = ((exit_price - pos.entry) if pos.side == "LONG" else (pos.entry - exit_price)) * pos.quantity
        exit_fee = abs(exit_price * pos.quantity) * TAKER_FEE_RATE
        return gross - exit_fee - pos.entry_fee, exit_price

    def _breakeven_price(self, pos: DemoPosition, tick_size: float = 0.0) -> float:
        """Цена на экране (mid/last), при которой net = 0: учитывает обе комиссии и проскальзывание."""
        f = TAKER_FEE_RATE
        slip = tick_size * SLIPPAGE_TICKS_PER_SIDE
        if pos.side == "LONG":
            exit_price = (pos.entry * pos.quantity + pos.entry_fee) / (pos.quantity * (1 - f))
            return exit_price + slip
        exit_price = (pos.entry * pos.quantity - pos.entry_fee) / (pos.quantity * (1 + f))
        return exit_price - slip

    def _default_explanation(self, pos: DemoPosition, reason: str, price: float, net: float) -> str:
        if reason == "TP":
            return (f"Цена {price:g} достигла тейк-профита {pos.take_profit:g} — прибыль зафиксирована. "
                    f"Чистый PnL {net:+.4f} USDT.")
        if reason == "SL":
            return (f"Цена {price:g} достигла стоп-лосса {pos.stop_loss:g} — убыток ограничен. "
                    f"Чистый PnL {net:+.4f} USDT. Состояние: {self._wall_text(pos)}.")
        return f"Закрыто по причине {reason}, чистый PnL {net:+.4f} USDT."

    def _close_position(self, symbol: str, price: float, tick_size: float, reason: str,
                        explanation: str = ""):
        pos = self.positions.get(symbol)
        if not pos or price <= 0:
            return
        net, exit_price = self._net_if_closed(pos, price, tick_size)
        gross = ((exit_price - pos.entry) if pos.side == "LONG" else (pos.entry - exit_price)) * pos.quantity
        exit_fee = abs(exit_price * pos.quantity) * TAKER_FEE_RATE
        self.balance += gross - exit_fee
        closed_at = time.time()
        holding_seconds = max(0.0, closed_at - pos.opened_at)
        if not explanation:
            explanation = self._default_explanation(pos, reason, price, net)
        pos.decision_log.append({
            "t": round(holding_seconds, 1), "decision": reason, "price": price,
            "net": round(net, 6), "wall": self._wall_text(pos), "note": explanation,
        })
        trade = {
            "symbol": symbol, "side": pos.side, "entry": pos.entry,
            "exit": exit_price, "result": reason, "gross": gross,
            "fees": pos.entry_fee + exit_fee, "net": net,
            "opened_at": pos.opened_at, "closed_at": closed_at,
            "holding_seconds": holding_seconds,
            "close_reason": reason, "actual_execution_price": exit_price,
            "wall_id": pos.wall_id,
            "wall_initial_notional": pos.wall_initial_notional,
            "wall_peak_notional": pos.wall_peak_notional,
            "wall_lifetime": pos.wall_lifetime,
            "wall_absorption_notional": pos.wall_absorption_notional,
            "wall_absorption_qty": pos.wall_absorption_qty,
            "entry_spread": pos.entry_spread,
            "spread_pct": pos.spread_pct,
            "expected_fees": pos.expected_fees,
            "expected_slippage": pos.expected_slippage,
            "expected_net_profit": pos.expected_net_profit,
            "wall_distance": pos.wall_distance,
            "wall_distance_pct": pos.wall_distance_pct,
            # --- почему вошли / почему закрылись ---
            "entry_explanation": pos.entry_reason,
            "close_explanation": explanation,
            "wall_state_at_close": self._wall_text(pos),
            "wall_notional_at_close": pos.wall_notional,
            "wall_alive_at_close": pos.wall_alive,
            "decision_log": pos.decision_log,
        }
        self.closed_trades.append(trade)
        self._save_trade_history()
        del self.positions[symbol]
        self._last_time_check.pop(symbol, None)
        message = f"DEMO CLOSE {reason} {symbol} @ {exit_price:g} | net {net:+.4f} USDT"
        self.last_events.append(message)
        self.last_events = self.last_events[-8:]
        self._log_event(reason, message)

    def on_price(self, symbol: str, price: float, tick_size: float = 0.0):
        """Regular TP/SL exits for the standard strategy; loss-limit / wall-break for the timed one."""
        self._tick_sizes[symbol] = tick_size
        pos = self.positions.get(symbol)
        if not pos or price <= 0:
            return
        if self.time_exit:
            # Мгновенные выходы time-стратегии: не ждём контрольной проверки.
            if self._loss_limit_hit(pos, price):
                self._close_position(symbol, price, tick_size, "LOSS_LIMIT",
                                     self._explain_exit(pos, price, tick_size, "LOSS_LIMIT"))
            elif self._wall_broken(pos, price, tick_size):
                self._close_position(symbol, price, tick_size, "WALL_BREAK",
                                     self._explain_exit(pos, price, tick_size, "WALL_BREAK"))
            return
        hit = None
        if pos.side == "LONG":
            if price >= pos.take_profit:
                hit = "TP"
            elif price <= pos.stop_loss:
                hit = "SL"
        else:
            if price <= pos.take_profit:
                hit = "TP"
            elif price >= pos.stop_loss:
                hit = "SL"
        if hit:
            self._close_position(symbol, price, tick_size, hit)

    def check_time_exits(self, prices: dict[str, float], tick_sizes: dict[str, float] | None = None):
        """
        Контрольные проверки time-стратегии (каждые TIME_CHECK_INTERVAL_SEC секунд):
          * чистый PnL > порога                      -> TIME_TP (фиксируем прибыль);
          * прошло TIME_MAX_HOLD_SEC и всё ещё <= 0  -> TIME_STOP (принудительно);
          * иначе держим и пишем в decision_log, выполнены ли условия удержания:
            стенка сохраняется + объём пополняется + цена реагирует в нужную сторону.
        Мгновенные выходы (лимит убытка, пробой/исчезновение стенки) обрабатываются отдельно:
        on_price() и check_wall_exit().
        """
        if not self.time_exit:
            return
        now = time.time()
        tick_sizes = tick_sizes or {}
        self._tick_sizes.update(tick_sizes)
        for symbol, pos in list(self.positions.items()):
            elapsed = now - pos.opened_at
            check_index = int(elapsed // self.time_check_interval)
            if check_index <= self._last_time_check.get(symbol, 0) and elapsed < self.time_max_hold:
                continue
            price = prices.get(symbol) or pos.entry
            if price <= 0:
                continue
            tick = tick_sizes.get(symbol, self._tick_sizes.get(symbol, 0.0))
            net, _ = self._net_if_closed(pos, price, tick)
            wall_txt = self._wall_text(pos)
            reacting = self._price_reacting(pos, price)
            react_txt = "цена идёт в нужную сторону" if reacting else "цена не реагирует в нужную сторону"

            if net > self.time_min_net:
                self._close_position(
                    symbol, price, tick, "TIME_TP",
                    f"Проверка на {elapsed:.0f}с: чистый PnL {net:+.4f} USDT > {self.time_min_net:+.4f} "
                    f"(после комиссий и проскальзывания) — фиксируем прибыль. "
                    f"Стенка: {wall_txt}; {react_txt}.")
            elif elapsed >= self.time_max_hold:
                self._close_position(
                    symbol, price, tick, "TIME_STOP",
                    f"Прошло {elapsed:.0f}с (лимит {self.time_max_hold:g}с), а чистый PnL всё ещё "
                    f"{net:+.4f} USDT ≤ {self.time_min_net:+.4f} — принудительное закрытие. "
                    f"Стенка: {wall_txt}; {react_txt}. Стенка не пробита и не исчезла, "
                    f"но цена не дала достаточного движения, чтобы покрыть комиссии.")
            else:
                replenished = pos.wall_replenish_ratio >= MIN_WALL_REPLENISH_RATIO
                missing = []
                if not replenished:
                    missing.append("объём стенки не пополняется")
                if not reacting:
                    missing.append("цена не реагирует в нужную сторону")
                note = (f"Чистый PnL {net:+.4f} USDT ≤ {self.time_min_net:+.4f}, фиксировать рано. "
                        f"Стенка: {wall_txt}; {react_txt}. ")
                note += ("Стенка сохраняется, объём пополняется, цена реагирует — продолжаем удерживать."
                         if not missing else
                         "Продолжаем удерживать, но слабое место: " + ", ".join(missing)
                         + f". Если ничего не изменится — закрытие на {self.time_max_hold:g}с.")
                pos.decision_log.append({
                    "t": round(elapsed, 1), "decision": "HOLD", "price": price,
                    "net": round(net, 6), "wall": wall_txt, "note": note,
                })
                pos.last_check_price = price
                self._last_time_check[symbol] = check_index

    def _load_trade_history(self) -> list[dict]:
        """Загружает всю историю; при первом запуске переносит старые сделки из demo_state.json."""
        history_path = self.history_path
        try:
            if history_path.exists():
                with history_path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return [item for item in data if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[DEMO] Не удалось прочитать историю сделок: {exc}")

        # Миграция старых записей, которые раньше попадали только в demo_state.json.
        try:
            state_path = self.state_path
            if state_path.exists():
                with state_path.open("r", encoding="utf-8") as f:
                    old_state = json.load(f)
                old_trades = old_state.get("closed_trades", [])
                if isinstance(old_trades, list) and old_trades:
                    self._write_trade_history(old_trades)
                    return [item for item in old_trades if isinstance(item, dict)]
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            print(f"[DEMO] Не удалось перенести старую историю: {exc}")
        return []

    def _write_trade_history(self, trades: list[dict]) -> None:
        path = self.history_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)

    def _save_trade_history(self) -> None:
        """Атомарная запись полного списка, без ограничения в 30 сделок."""
        try:
            self._write_trade_history(self.closed_trades)
        except OSError as exc:
            print(f"[DEMO] ОШИБКА сохранения истории сделок: {exc}")

    def _log_event(self, kind: str, text: str):
        self.event_history.append({"ts": time.time(), "kind": kind, "text": text})
        self.event_history = self.event_history[-200:]

    def snapshot(self, prices: dict) -> dict:
        """Состояние для второго терминала (positions.py)."""
        positions = []
        for sym, pos in self.positions.items():
            price = prices.get(sym) or pos.entry
            d = asdict(pos)
            d["price"] = price
            d["upnl"] = self.unrealized_pnl(sym, price)          # грязный PnL: БЕЗ комиссий
            tick = self._tick_sizes.get(sym, 0.0)
            d["net"], _ = self._net_if_closed(pos, price, tick)  # то, по чему бот решает выходить
            d["breakeven"] = self._breakeven_price(pos, tick)    # цена, с которой net станет > 0
            d["wall_status"] = self._wall_text(pos)
            positions.append(d)
        return {
            "ts": time.time(),
            "balance": self.balance,
            "start_balance": self.start_balance,
            "closed_net": self.total_net_closed,
            "positions": positions,
            "closed_trades": self.closed_trades,  # вся история, не только последние 30
            "closed_count": len(self.closed_trades),
            "events": self.event_history[-40:],
        }

    def unrealized_pnl(self, symbol: str, price: float) -> float:
        pos = self.positions.get(symbol)
        if not pos:
            return 0.0
        diff = price - pos.entry if pos.side == "LONG" else pos.entry - price
        return diff * pos.quantity

    @property
    def total_net_closed(self):
        return sum(t["net"] for t in self.closed_trades)

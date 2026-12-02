from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, asdict
import json
import logging
import time
import uuid
from pathlib import Path

from config import (
    DEMO_MARGIN_USDT, DEMO_LEVERAGE, DEMO_START_BALANCE_USDT,
    TAKER_FEE_RATE, SLIPPAGE_TICKS_PER_SIDE,
    MOMENTUM_ENABLED, MOMENTUM_LEVEL_LOOKBACK_M5, MOMENTUM_MIN_TOUCHES,
    MOMENTUM_LEVEL_TOLERANCE_PCT, MOMENTUM_BREAKOUT_BUFFER_PCT,
    MOMENTUM_VOLUME_MULTIPLIER, MOMENTUM_AGGRESSOR_RATIO,
    MOMENTUM_MAX_SPREAD_PCT, MOMENTUM_BOOK_IMBALANCE_MIN,
    MOMENTUM_TP_PCT, MOMENTUM_SL_PCT, MOMENTUM_MAX_HOLD_SEC,
    MOMENTUM_FADE_WINDOW_SEC, MOMENTUM_STATE_PATH, MOMENTUM_HISTORY_PATH,
)
from core.models import BookState, Instrument, Trade

log = logging.getLogger("masb.momentum")


@dataclass
class Candle:
    start: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    buy_volume: float = 0.0
    trades: int = 0


@dataclass
class MomentumPosition:
    symbol: str
    side: str
    entry: float
    quantity: float
    take_profit: float
    stop_loss: float
    opened_at: float
    entry_fee: float
    signal_id: str
    level: float
    entry_reason: str


class MomentumBreakout:
    """M5 horizontal levels + live M1/trade-flow breakout; paper trading only."""

    def __init__(self):
        self.candles: dict[tuple[str, int], deque[Candle]] = defaultdict(
            lambda: deque(maxlen=300)
        )
        self.current: dict[tuple[str, int], Candle] = {}
        self.recent_trades: dict[str, deque[tuple[float, float, float]]] = defaultdict(
            lambda: deque(maxlen=5000)
        )
        self.positions: dict[str, MomentumPosition] = {}
        self.used_breakouts: set[tuple[str, str, int]] = set()
        self.balance = DEMO_START_BALANCE_USDT
        self.history: list[dict] = self._load_history()
        self.last_events: deque[str] = deque(maxlen=12)
        self._load_state()

    def _load_history(self):
        try:
            data = json.loads(Path(MOMENTUM_HISTORY_PATH).read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _load_state(self):
        try:
            data = json.loads(Path(MOMENTUM_STATE_PATH).read_text(encoding="utf-8"))
            self.balance = float(data.get("balance", self.balance))
            for symbol, raw in data.get("open_positions", {}).items():
                try:
                    self.positions[symbol] = MomentumPosition(**raw)
                except (TypeError, ValueError):
                    log.warning("Skipping invalid saved MomentumBreakout position for %s", symbol)
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        state_path, history_path = Path(MOMENTUM_STATE_PATH), Path(MOMENTUM_HISTORY_PATH)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        for path, payload in (
            (state_path, {"balance": self.balance, "open_positions": {
                symbol: asdict(pos) for symbol, pos in self.positions.items()
            }}),
            (history_path, self.history[-5000:]),
        ):
            tmp = path.with_suffix(path.suffix + ".tmp")
            try:
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(path)
            except OSError:
                log.exception("Cannot save MomentumBreakout file %s", path)

    def on_trade(self, trade: Trade):
        """Build local 1m and 5m candles from the existing aggTrade WebSocket."""
        ts = trade.timestamp_ms / 1000.0
        self.recent_trades[trade.symbol].append((ts, trade.qty, 1.0 if trade.side == "Buy" else 0.0))
        for minutes in (1, 5):
            seconds = minutes * 60
            bucket = int(ts // seconds) * seconds
            key = (trade.symbol, minutes)
            candle = self.current.get(key)
            if candle is None or candle.start != bucket:
                if candle is not None:
                    self.candles[key].append(candle)
                self.current[key] = Candle(
                    start=bucket, open=trade.price, high=trade.price,
                    low=trade.price, close=trade.price,
                )
                candle = self.current[key]
            candle.high = max(candle.high, trade.price)
            candle.low = min(candle.low, trade.price)
            candle.close = trade.price
            candle.volume += trade.qty
            if trade.side == "Buy":
                candle.buy_volume += trade.qty
            candle.trades += 1

        self._trim_trades(trade.symbol, ts)

    def _trim_trades(self, symbol: str, now: float):
        q = self.recent_trades[symbol]
        while q and now - q[0][0] > 90:
            q.popleft()

    def _levels(self, symbol: str):
        bars = list(self.candles[(symbol, 5)])
        if len(bars) < max(8, MOMENTUM_LEVEL_LOOKBACK_M5 // 2):
            return None
        bars = bars[-MOMENTUM_LEVEL_LOOKBACK_M5:]
        highs = [bar.high for bar in bars]
        lows = [bar.low for bar in bars]
        resistance, support = max(highs), min(lows)
        tolerance = max(resistance, support) * MOMENTUM_LEVEL_TOLERANCE_PCT / 100.0
        high_touches = sum(abs(value - resistance) <= tolerance for value in highs)
        low_touches = sum(abs(value - support) <= tolerance for value in lows)
        return (
            resistance if high_touches >= MOMENTUM_MIN_TOUCHES else None,
            support if low_touches >= MOMENTUM_MIN_TOUCHES else None,
            high_touches, low_touches,
        )

    def _flow(self, symbol: str, now: float):
        trades = [item for item in self.recent_trades[symbol] if now - item[0] <= 10]
        volume_10s = sum(qty for _, qty, _ in trades)
        buy_volume = sum(qty for _, qty, is_buy in trades if is_buy)
        sell_volume = volume_10s - buy_volume
        m1 = list(self.candles[(symbol, 1)])[-20:]
        baseline_10s = (sum(c.volume for c in m1) / len(m1) / 6.0) if m1 else 0.0
        ratio = volume_10s / baseline_10s if baseline_10s > 0 else 0.0
        buy_ratio = buy_volume / volume_10s if volume_10s > 0 else 0.5
        return ratio, buy_ratio, volume_10s

    @staticmethod
    def _book_imbalance(book: BookState, levels: int = 5):
        bids = sum(price * qty for price, qty in book.top_levels("BID", levels))
        asks = sum(price * qty for price, qty in book.top_levels("ASK", levels))
        total = bids + asks
        return (bids - asks) / total if total > 0 else 0.0

    def evaluate(self, book: BookState, instrument: Instrument, now: float | None = None):
        if not MOMENTUM_ENABLED or not book.is_fresh(5.0):
            return None
        symbol = book.symbol
        if symbol in self.positions:
            return None
        mid = book.mid_price()
        if mid <= 0 or book.spread() / mid * 100 > MOMENTUM_MAX_SPREAD_PCT:
            return None
        levels = self._levels(symbol)
        if not levels:
            return None
        resistance, support, high_touches, low_touches = levels
        now = now or time.time()
        volume_ratio, buy_ratio, volume_10s = self._flow(symbol, now)
        if volume_ratio < MOMENTUM_VOLUME_MULTIPLIER:
            return None
        imbalance = self._book_imbalance(book)
        buffer = max(mid * MOMENTUM_BREAKOUT_BUFFER_PCT / 100.0, instrument.tick_size)

        side, level, touches = None, None, 0
        if resistance and mid >= resistance + buffer:
            side, level, touches = "LONG", resistance, high_touches
            if buy_ratio < MOMENTUM_AGGRESSOR_RATIO or imbalance < MOMENTUM_BOOK_IMBALANCE_MIN:
                return None
        elif support and mid <= support - buffer:
            side, level, touches = "SHORT", support, low_touches
            if buy_ratio > 1.0 - MOMENTUM_AGGRESSOR_RATIO or imbalance > -MOMENTUM_BOOK_IMBALANCE_MIN:
                return None
        if side is None:
            return None

        # One entry per level and direction until the process restarts; avoids
        # re-entering the same breakout on every following minute.
        key = (symbol, side, int(round(level * 100000)))
        if key in self.used_breakouts:
            return None
        self.used_breakouts.add(key)
        entry = book.best_ask() if side == "LONG" else book.best_bid()
        tp_dist = entry * MOMENTUM_TP_PCT / 100.0
        sl_dist = entry * MOMENTUM_SL_PCT / 100.0
        reason = (
            f"M5 level={level:.8g}; touches={touches}; M1/trade volume={volume_ratio:.2f}x; "
            f"aggressor_buy={buy_ratio:.1%}; book_imbalance={imbalance:+.3f}"
        )
        return {
            "signal_id": uuid.uuid4().hex, "symbol": symbol, "side": side,
            "entry": entry,
            "take_profit": entry + tp_dist if side == "LONG" else entry - tp_dist,
            "stop_loss": entry - sl_dist if side == "LONG" else entry + sl_dist,
            "level": level, "reason": reason, "timestamp": now,
        }

    def open_signal(self, signal: dict):
        symbol = signal["symbol"]
        if symbol in self.positions or signal["entry"] <= 0:
            return False
        notional = DEMO_MARGIN_USDT * DEMO_LEVERAGE
        qty = notional / signal["entry"]
        fee = notional * TAKER_FEE_RATE
        self.balance -= fee
        self.positions[symbol] = MomentumPosition(
            symbol=symbol, side=signal["side"], entry=signal["entry"],
            quantity=qty, take_profit=signal["take_profit"], stop_loss=signal["stop_loss"],
            opened_at=signal["timestamp"], entry_fee=fee, signal_id=signal["signal_id"],
            level=signal["level"], entry_reason=signal["reason"],
        )
        message = f"MOMENTUM OPEN {signal['side']} {symbol} @ {signal['entry']:.8g} | {signal['reason']}"
        self.last_events.append(message)
        log.warning(message)
        self._save()
        return True

    def on_price(self, symbol: str, price: float, tick_size: float = 0.0, now: float | None = None):
        pos = self.positions.get(symbol)
        if not pos or price <= 0:
            return
        now = now or time.time()
        elapsed = now - pos.opened_at
        if pos.side == "LONG":
            hit_tp, hit_sl = price >= pos.take_profit, price <= pos.stop_loss
        else:
            hit_tp, hit_sl = price <= pos.take_profit, price >= pos.stop_loss
        if hit_sl:
            self._close(symbol, price, tick_size, "SL", now)
            return
        if hit_tp:
            self._close(symbol, price, tick_size, "TP", now)
            return

        if elapsed >= MOMENTUM_FADE_WINDOW_SEC:
            _, buy_ratio, _ = self._flow(symbol, now)
            faded = buy_ratio < 0.50 if pos.side == "LONG" else buy_ratio > 0.50
            if faded:
                self._close(symbol, price, tick_size, "MOMENTUM_FADE", now)
                return
        if elapsed >= MOMENTUM_MAX_HOLD_SEC:
            self._close(symbol, price, tick_size, "TIMEOUT", now)

    def _close(self, symbol: str, price: float, tick_size: float, reason: str, now: float):
        pos = self.positions.pop(symbol, None)
        if not pos:
            return
        slip = tick_size * SLIPPAGE_TICKS_PER_SIDE
        exit_price = price - slip if pos.side == "LONG" else price + slip
        gross = ((exit_price - pos.entry) if pos.side == "LONG" else (pos.entry - exit_price)) * pos.quantity
        exit_fee = abs(exit_price * pos.quantity) * TAKER_FEE_RATE
        net = gross - pos.entry_fee - exit_fee
        self.balance += gross - exit_fee
        record = {
            **asdict(pos), "exit": exit_price, "close_reason": reason,
            "gross": gross, "fees": pos.entry_fee + exit_fee, "net": net,
            "closed_at": now, "holding_seconds": now - pos.opened_at,
        }
        self.history.append(record)
        self.last_events.append(
            f"MOMENTUM CLOSE {reason} {symbol} @ {exit_price:.8g} | net={net:+.5f} USDT"
        )
        log.warning(self.last_events[-1])
        self._save()


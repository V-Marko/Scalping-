from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import aiosqlite

from config import (
    DATABASE_PATH, TAKER_FEE_RATE, SLIPPAGE_TICKS_PER_SIDE,
    DEMO_MARGIN_USDT, DEMO_LEVERAGE, BACKTEST_TP_TICKS, BACKTEST_SL_TICKS,
)


@dataclass
class TradeResult:
    signal_id: str
    symbol: str
    side: str
    tp_ticks: int
    sl_ticks: int
    entry: float
    exit: float
    qty: float
    gross_pnl: float
    fees: float
    slippage: float
    net_pnl: float
    outcome: str
    entry_ts: float
    exit_ts: float


class Backtester:
    """Independent TP/SL grid replay over recorded signal and aggregate-trade data."""

    def __init__(self, db_path=DATABASE_PATH, fee_rate=TAKER_FEE_RATE,
                 slippage_ticks=SLIPPAGE_TICKS_PER_SIDE, notional=None):
        self.db_path = str(db_path)
        self.fee_rate = float(fee_rate)
        self.slippage_ticks = int(slippage_ticks)
        self.notional = float(notional or DEMO_MARGIN_USDT * DEMO_LEVERAGE)

    async def load_data(self):
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            signals = await (await db.execute(
                "SELECT * FROM signals ORDER BY ts ASC"
            )).fetchall()
            trades = await (await db.execute(
                "SELECT symbol, ts, side, price, quantity FROM trades ORDER BY ts ASC"
            )).fetchall()
        return [dict(x) for x in signals], [dict(x) for x in trades]

    def replay_variant(self, signals, trades, tp_ticks: int, sl_ticks: int):
        by_symbol = {}
        for trade in trades:
            by_symbol.setdefault(trade["symbol"], []).append(trade)
        results = []
        for sig in signals:
            entry = float(sig["entry"])
            tick = float(sig["tick_size"])
            side = sig["side"]
            if entry <= 0 or tick <= 0 or side not in ("LONG", "SHORT"):
                continue
            tp = entry + tp_ticks * tick if side == "LONG" else entry - tp_ticks * tick
            sl = entry - sl_ticks * tick if side == "LONG" else entry + sl_ticks * tick
            direction = 1 if side == "LONG" else -1
            qty = self.notional / entry
            exit_level = exit_ts = outcome = None
            for trade in by_symbol.get(sig["symbol"], []):
                if trade["ts"] <= sig["ts"]:
                    continue
                price = float(trade["price"])
                hit_tp = price >= tp if side == "LONG" else price <= tp
                hit_sl = price <= sl if side == "LONG" else price >= sl
                if hit_tp or hit_sl:
                    # If a single print crosses both levels (bad/degenerate geometry),
                    # conservatively count the stop first.
                    if hit_sl:
                        exit_level, outcome = sl, "SL"
                    else:
                        exit_level, outcome = tp, "TP"
                    exit_ts = trade["ts"]
                    break
            if exit_level is None:
                continue
            slip = self.slippage_ticks * tick
            exit_price = exit_level - slip if side == "LONG" else exit_level + slip
            gross = (exit_level - entry) * qty * direction
            entry_fee = entry * qty * self.fee_rate
            exit_fee = abs(exit_price * qty) * self.fee_rate
            fees = entry_fee + exit_fee
            slippage_cost = slip * qty
            results.append(TradeResult(
                signal_id=sig["signal_id"], symbol=sig["symbol"], side=side,
                tp_ticks=tp_ticks, sl_ticks=sl_ticks, entry=entry, exit=exit_price,
                qty=qty, gross_pnl=gross, fees=fees, slippage=slippage_cost,
                net_pnl=gross - fees - slippage_cost, outcome=outcome,
                entry_ts=sig["ts"], exit_ts=exit_ts,
            ))
        return results

    @staticmethod
    def metrics(results):
        closed = len(results)
        wins = [r.net_pnl for r in results if r.net_pnl > 0]
        losses = [r.net_pnl for r in results if r.net_pnl < 0]
        gross_profit, gross_loss = sum(wins), abs(sum(losses))
        equity = peak = max_dd = 0.0
        for result in sorted(results, key=lambda r: r.exit_ts):
            equity += result.net_pnl
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)
        return {
            "trades": closed,
            "tp_count": sum(r.outcome == "TP" for r in results),
            "sl_count": sum(r.outcome == "SL" for r in results),
            "win_rate_pct": len(wins) / closed * 100 if closed else 0.0,
            "profit_factor": gross_profit / gross_loss if gross_loss else None,
            "gross_pnl_usdt": sum(r.gross_pnl for r in results),
            "fees_usdt": sum(r.fees for r in results),
            "slippage_cost_usdt": sum(r.slippage for r in results),
            "net_profit_usdt": sum(r.net_pnl for r in results),
            "average_win_usdt": sum(wins) / len(wins) if wins else 0.0,
            "average_loss_usdt": sum(losses) / len(losses) if losses else 0.0,
            "maximum_drawdown_usdt": max_dd,
        }

    async def run_grid(self, tp_values=BACKTEST_TP_TICKS, sl_values=BACKTEST_SL_TICKS):
        signals, trades = await self.load_data()
        rows = []
        detail = {}
        for tp in tp_values:
            for sl in sl_values:
                results = self.replay_variant(signals, trades, int(tp), int(sl))
                key = f"TP{tp}_SL{sl}"
                rows.append({"tp_ticks": int(tp), "sl_ticks": int(sl), **self.metrics(results)})
                detail[key] = [asdict(r) for r in results]
        rows.sort(key=lambda x: x["net_profit_usdt"], reverse=True)
        return {
            "summary": rows,
            "details": detail,
            "input": {"signals": len(signals), "market_trades": len(trades),
                      "fee_rate_per_side": self.fee_rate,
                      "slippage_ticks_per_exit": self.slippage_ticks,
                      "notional_usdt": self.notional},
            "warning": "Historical replay is only as complete as recorded signals/trades. It does not model queue position, spread, market impact, or unrecorded signals. Not investment advice.",
        }


async def _main():
    parser = argparse.ArgumentParser(description="Compare TP/SL combinations with fees and slippage")
    parser.add_argument("--db", default=str(DATABASE_PATH))
    parser.add_argument("--fee", type=float, default=TAKER_FEE_RATE, help="Fee rate per side")
    parser.add_argument("--slippage-ticks", type=int, default=SLIPPAGE_TICKS_PER_SIDE)
    parser.add_argument("--tp", type=int, nargs="+", default=list(BACKTEST_TP_TICKS))
    parser.add_argument("--sl", type=int, nargs="+", default=list(BACKTEST_SL_TICKS))
    parser.add_argument("--out", default="backtest_grid_results.json")
    args = parser.parse_args()
    payload = await Backtester(args.db, args.fee, args.slippage_ticks).run_grid(args.tp, args.sl)
    Path(args.out).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"input": payload["input"], "summary": payload["summary"]}, indent=2))
    if not payload["input"]["signals"] or not payload["input"]["market_trades"]:
        print("Пока недостаточно записанных сигналов/сделок. Запусти демо-бота для накопления данных, затем повтори тест.")


if __name__ == "__main__":
    asyncio.run(_main())

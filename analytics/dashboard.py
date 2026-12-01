from __future__ import annotations
import os
from datetime import datetime

from core.models import BookState, Wall
from strategy.demo_trader import DemoTrader


def _fmt_qty(qty: float) -> str:
    if qty >= 1000:
        return f"{qty:,.2f}"
    if qty >= 1:
        return f"{qty:.4f}"
    return f"{qty:.6f}"


class Dashboard:
    """Terminal order-book ladder and paper-trading dashboard; no DB/GUI required."""
    def __init__(self, symbols: list[str], trader: DemoTrader):
        self.symbols = symbols
        self.trader = trader
        self.latest: dict[str, tuple[BookState, list[Wall]]] = {}
        self.last_draw = 0.0

    def update(self, book: BookState, walls: list[Wall]):
        self.latest[book.symbol] = (book, walls)

    def render(self):
        os.system("cls" if os.name == "nt" else "clear")
        print("=" * 112)
        print(" MASB | BINANCE USDⓈ-M FUTURES | ORDER BOOK + DEMO TRADING (PAPER ONLY)")
        print(f" {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Balance: {self.trader.balance:.4f} USDT | "
              f"Closed net: {self.trader.total_net_closed:+.4f} USDT | Open positions: {len(self.trader.positions)}")
        print("=" * 112)
        for symbol in self.symbols:
            pair = self.latest.get(symbol)
            print(f"\n[{symbol}]")
            if not pair or not pair[0].ready:
                print("  Synchronizing order book...")
                continue
            book, walls = pair
            bid = book.top_levels("BID", 10)
            ask = book.top_levels("ASK", 10)
            mid = book.mid_price()
            print(f" Mid: {mid:.8g} | Spread: {book.spread():.8g} ({book.spread() / mid * 100.0:.5f}%) | Update ID: {book.update_id}")
            print("       BID QTY       BID PRICE  |  ASK PRICE       ASK QTY       WALL")
            for i in range(10):
                bp, bq = bid[i] if i < len(bid) else (0.0, 0.0)
                ap, aq = ask[i] if i < len(ask) else (0.0, 0.0)
                bmark = "BID WALL" if any(w.side == "BID" and w.low_price <= bp <= w.high_price for w in walls) else ""
                amark = "ASK WALL" if any(w.side == "ASK" and w.low_price <= ap <= w.high_price for w in walls) else ""
                print(f" {i+1:>2} { _fmt_qty(bq):>13} {bp:>14.8g}  |  {ap:>14.8g} {_fmt_qty(aq):>13}  {bmark or amark}")
            if walls:
                print(" Walls:")
                for wall in sorted(walls, key=lambda w: w.notional, reverse=True)[:6]:
                    print(f"  {wall.side:<3} {wall.center_price:.8g} | ${wall.notional:,.0f} | "
                          f"age {wall.lifetime:5.1f}s | {wall.volume_change:+,.0f} USDT | "
                          f"absorb {wall.absorption_ratio:.1%} | refill {wall.replenish_ratio:.1%} | stability {wall.stability_ratio:.0%}")
            else:
                print(" Walls: none detected")
        print("\n" + "-" * 112)
        print(" Позиции и события входа/выхода -> второй терминал: python positions.py")
        print("\n Ctrl+C — stop | Public market data only | No real orders are sent")

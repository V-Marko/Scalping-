
from __future__ import annotations

import os
import sys
import time

# Для просмотра TIME-позиций:
# python opentrades.py --time
if "--time" in sys.argv:
    os.environ["MASB_POSITION_STATE"] = "time"

from positions import (
    color,
    BOLD,
    fmt_dur,
    pnl_color,
    GREEN,
    YELLOW,
    RED,
    load,
)

DIM = "\033[2m"
REFRESH = 1.0


def render_open_trades(st: dict) -> None:
    positions = st.get("positions", [])

    print(color(
        f"\n ОТКРЫТЫЕ ПОЗИЦИИ ({len(positions)})",
        BOLD
    ))

    if not positions:
        print(color(
            " Нет открытых позиций — бот ждёт сигнал.",
            YELLOW
        ))
        return

    print(
        f" {'SYMBOL':<14}"
        f"{'SIDE':<7}"
        f"{'ENTRY':>12}"
        f"{'PRICE':>12}"
        f"{'TP':>12}"
        f"{'SL':>12}"
        f"{'uPnL':>11}"
        f"{'%':>8}"
        f"{'AGE':>8}"
        f"{'NET':>11}"
        f"{'EXIT AT':>13}"
    )

    for p in sorted(
        positions,
        key=lambda x: x.get("opened_at", 0)
    ):
        entry = float(p.get("entry", 0))
        price = float(p.get("price", 0))
        quantity = float(p.get("quantity", 0))

        up = float(p.get("upnl", 0))
        net = float(p.get("net", up))

        notional = entry * quantity
        pct = up / notional * 100 if notional else 0

        side_name = p.get("side", "")
        side = color(
            f"{side_name:<7}",
            GREEN if side_name == "LONG" else RED
        )

        age = time.time() - p.get("opened_at", time.time())

        exit_at = p.get("breakeven")
        exit_txt = (
            f"{exit_at:>13.8g}"
            if exit_at is not None
            else f"{'-':>13}"
        )

        print(
            f" {p.get('symbol', ''):<14}"
            f"{side}"
            f"{entry:>12.8g}"
            f"{price:>12.8g}"
            f"{p.get('take_profit', 0):>12.8g}"
            f"{p.get('stop_loss', 0):>12.8g}"
            + pnl_color(up, "%+11.4f" % up)
            + pnl_color(pct, "%+7.3f%%" % pct)
            + f"{fmt_dur(age):>8}"
            + pnl_color(net, "%+11.4f" % net)
            + exit_txt
        )

    print(color(
        "\n uPnL = грязный результат (без комиссий)."
        "\n NET = uPnL - комиссия входа - комиссия выхода - проскальзывание."
        "\n Бот выходит, когда NET > 0."
        "\n EXIT AT = расчётная цена выхода в безубыток с учётом расходов.",
        DIM
    ))


def main():
    try:
        while True:
            st = load()

            os.system("cls" if os.name == "nt" else "clear")

            if st is None:
                print("Ожидание данных от торгового бота...")
            else:
                render_open_trades(st)

            print(
                f"\n Обновление терминала: каждые {REFRESH:.0f} сек."
            )
            print(" Ctrl+C — выход")

            time.sleep(REFRESH)

    except KeyboardInterrupt:
        print("\n Терминал остановлен.")


if __name__ == "__main__":
    main()

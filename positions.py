r"""
Терминал №2: позиции и события демо-торговли.

Запуск (в отдельном окне PowerShell, пока main.py работает в первом):
    .venv\Scripts\Activate.ps1
    python positions.py

Скрипт ничего не торгует и не подключается к бирже — только читает
data/demo_state.json, который каждые 0.5с обновляет main.py.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

from config import STATE_PATH, TIME_STATE_PATH

try:
    import winsound  # только Windows
except ImportError:  # pragma: no cover
    winsound = None

REFRESH = 0.1
W = 112

RESET, GREEN, RED, YELLOW, CYAN, BOLD = "\033[0m", "\033[92m", "\033[91m", "\033[93m", "\033[96m", "\033[1m"
if os.name == "nt":
    os.system("")  # включает ANSI-цвета в PowerShell


def color(text: str, c: str) -> str:
    return f"{c}{text}{RESET}"


def pnl_color(v: float, text: str) -> str:
    return color(text, GREEN if v > 0 else RED if v < 0 else RESET)


def pnl_color_code(v: float) -> str:
    return GREEN if v > 0 else RED if v < 0 else RESET


def fmt_dur(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}m{sec % 60:02d}s" if sec >= 60 else f"{sec}s"


STATE_FILE = TIME_STATE_PATH if os.environ.get("MASB_POSITION_STATE") == "time" else STATE_PATH


def load():
    for _ in range(3):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (json.JSONDecodeError, PermissionError):
            time.sleep(0.05)
    return None


def beep(kind: str):
    return
    # if not winsound:
    #     print("\a", end="")
    #     return
    # try:
    #     if kind == "OPEN":
    #         winsound.Beep(1000, 200)
    #     elif kind == "TP":
    #         winsound.Beep(1400, 150); winsound.Beep(1800, 200)
    #     else:
    #         winsound.Beep(500, 400)
    # except RuntimeError:
    #     pass


def render(st: dict):
    os.system("cls" if os.name == "nt" else "clear")
    age = time.time() - st["ts"]
    online = age < 5
    status = color("● BOT ONLINE", GREEN) if online else color(f"● BOT OFFLINE (данные {age:.0f}с назад)", RED)
    print("=" * W)
    from config import TIME_CHECK_INTERVAL_SEC, TIME_MAX_HOLD_SEC
    is_time = os.environ.get("MASB_POSITION_STATE") == "time"
    mode = (f"TIME EXIT (проверка каждые {TIME_CHECK_INTERVAL_SEC:g}с, максимум {TIME_MAX_HOLD_SEC:g}с)"
            if is_time else "TP / SL")
    print(f" MASB | {mode} | ПОЗИЦИИ И СДЕЛКИ (DEMO)   {status}   {datetime.now():%H:%M:%S}")
    unreal = sum(p["upnl"] for p in st["positions"])
    equity = st["balance"] + unreal
    closed_net = st["closed_net"]
    closed_txt = pnl_color(closed_net, "%+.4f" % closed_net)
    unreal_txt = pnl_color(unreal, "%+.4f" % unreal)
    print(" Balance: %.4f | Equity: %.4f | Closed net: %s | Open uPnL: %s | Closed trades: %d"
          % (st["balance"], equity, closed_txt, unreal_txt, st["closed_count"]))
    print("=" * W)

    # ---- открытые позиции
    print(color(f"\n ОТКРЫТЫЕ ПОЗИЦИИ ({len(st['positions'])})", BOLD))
    if st["positions"]:
        print(f" {'SYMBOL':<14}{'SIDE':<7}{'ENTRY':>12}{'PRICE':>12}{'TP':>12}{'SL':>12}{'uPnL':>11}{'%':>8}{'AGE':>8}"
              f"{'NET':>11}{'EXIT AT':>13}")
        for p in sorted(st["positions"], key=lambda x: x["opened_at"]):
            notional = p["entry"] * p["quantity"]
            pct = p["upnl"] / notional * 100 if notional else 0
            side = color(f"{p['side']:<7}", GREEN if p["side"] == "LONG" else RED)
            up = p["upnl"]
            net = p.get("net", up)
            be = p.get("breakeven")
            be_txt = f"{be:>13.8g}" if be else f"{'-':>13}"
            print(f" {p['symbol']:<14}{side}{p['entry']:>12.8g}{p['price']:>12.8g}"
                  f"{p['take_profit']:>12.8g}{p['stop_loss']:>12.8g}"
                  + pnl_color(up, "%+11.4f" % up) + pnl_color(pct, "%+7.3f%%" % pct)
                  + f"{fmt_dur(time.time() - p['opened_at']):>8}"
                  + pnl_color(net, "%+11.4f" % net) + be_txt)
        for p in sorted(st["positions"], key=lambda x: x["opened_at"]):
            if p.get("wall_status"):
                print(f"   {p['symbol']}: {p['wall_status']}")
        print(color(" uPnL = грязный результат (без комиссий). NET = uPnL - комиссия входа - комиссия выхода - проскальзывание."
                    "\n Бот выходит, когда NET > 0, т.е. когда PRICE дойдёт до EXIT AT (LONG: выше, SHORT: ниже).", DIM if 'DIM' in globals() else ""))
    else:
        print(color(" Нет открытых позиций — бот ждёт сигнал (стена ≥30с + близко к цене + absorb + реакция).", YELLOW))

    # ---- вся история закрытых сделок (новые сверху)
    trades = st["closed_trades"][::-1]
    print(color(f"\n ВСЕ ЗАКРЫТЫЕ СДЕЛКИ ({len(trades)} всего)", BOLD))
    if trades:
        wins = sum(1 for t in st["closed_trades"] if t["net"] > 0)
        print(f" {'TIME':<10}{'SYMBOL':<12}{'SIDE':<6}{'ENTRY':>11}{'EXIT':>11}{'RES':<12}{'HELD':>8}{'WALL':>10}{'MAX':>10}{'LIFE':>7}{'ABS':>8}{'SPR%':>8}{'DIST':>8}{'FEES':>8}{'SLIP':>8}{'EXP.NET':>10}{'NET':>10}")
        for t in trades:
            wall = t.get('wall_initial_notional', 0.0)
            peak = t.get('wall_peak_notional', wall)
            life = t.get('wall_lifetime', 0.0)
            absn = t.get('wall_absorption_notional', 0.0)
            spr_pct = t.get('spread_pct', 0.0)
            dist = t.get('wall_distance_pct', 0.0)
            fees = t.get('expected_fees', 0.0)
            slip = t.get('expected_slippage', 0.0)
            exp_net = t.get('expected_net_profit', 0.0)
            exit_price = t.get('actual_execution_price', t.get('exit', 0.0))
            reason = t.get('close_reason', t.get('result', ''))
            held = t.get('holding_seconds', t.get('closed_at', 0) - t.get('opened_at', 0))
            print(f" {datetime.fromtimestamp(t['closed_at']):%H:%M:%S}  {t['symbol']:<12}{t['side']:<6}"
                  f"{t['entry']:>11.8g}{exit_price:>11.8g}{reason:<12}{held:>7.2f}s"
                  f"${wall/1000:>8.1f}k${peak/1000:>8.1f}k{fmt_dur(life):>7}{absn/1000:>7.1f}k"
                  f"{spr_pct:>8.5f}{dist:>7.3f}%{fees:>8.4f}{slip:>8.4f}{exp_net:>+10.4f}"
                  + pnl_color(t["net"], "%+10.4f" % t["net"]))
        print(" WALL=стенка при входе | MAX=максимальный размер | LIFE=жизнь стенки | ABS=поглощённый объём")
        print(" SPR%=Bid/Ask spread при входе | DIST=дистанция до стенки | FEES/SLIP=ожидаемые расходы | EXP.NET=ожидаемая чистая прибыль")
        print(color("\n ПОЧЕМУ ЗАКРЫЛИСЬ (последние 8)", BOLD))
        for t in trades[:8]:
            why = t.get("close_explanation") or "(нет объяснения — сделка из старой версии)"
            print(f" {datetime.fromtimestamp(t['closed_at']):%H:%M:%S}  {t['symbol']:<12}"
                  + color(f"{t.get('close_reason', t.get('result', '')):<12}", pnl_color_code(t["net"])))
            print(f"    вход:  {t.get('entry_explanation', '') or '-'}"[:W + 40])
            print(f"    выход: {why}"[:W + 200])
        print(f" Winrate (последние {len(st['closed_trades'])}): {wins / len(st['closed_trades']):.0%}")
    else:
        print(" Пока нет закрытых сделок.")

    # ---- события
    print(color("\n СОБЫТИЯ", BOLD))
    events = st["events"][-12:][::-1]
    if not events:
        print(" Пока ничего не происходило.")
    for e in events:
        c = CYAN if e["kind"] == "OPEN" else GREEN if e["kind"] in ("TP", "TIME_TP") else RED
        print(f" {datetime.fromtimestamp(e['ts']):%H:%M:%S}  {color(e['text'], c)}")
    print("\n Ctrl+C — выход (бот в первом терминале продолжит работать)")


def main():
    seen = 0
    first = True
    try:
        while True:
            st = load()
            if st is None:
                os.system("cls" if os.name == "nt" else "clear")
                print(f" Жду данные от main.py ({STATE_FILE}) ...\n Запусти python main.py в первом терминале.")
            else:
                if first:  # при старте не пищим за старую историю
                    seen = len(st["events"]) and st["events"][-1]["ts"]
                    first = False
                for e in st["events"]:
                    if e["ts"] > seen:
                        beep(e["kind"])
                        seen = e["ts"]
                render(st)
            time.sleep(REFRESH)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()


from __future__ import annotations

import argparse
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from config import (
    STATE_PATH,
    TRADES_HISTORY_PATH,
    TIME_TRADES_HISTORY_PATH,
    DEMO_START_BALANCE_USDT,
)

# Файлы обеих стратегий
FILES = (
    Path(TRADES_HISTORY_PATH),
    Path(TIME_TRADES_HISTORY_PATH),
    Path(STATE_PATH),
)


def bot_looks_running(max_age: float = 5.0) -> bool:
    state = Path(STATE_PATH)

    try:
        return (
            state.exists()
            and (time.time() - state.stat().st_mtime) < max_age
        )
    except OSError:
        return False


def reset_trades(archive: bool = False) -> list[Path]:
    existing = [p for p in FILES if p.exists()]

    if archive and existing:
        dest = (
            Path(TRADES_HISTORY_PATH).parent
            / "archive"
            / datetime.now().strftime("%Y%m%d_%H%M%S")
        )

        dest.mkdir(parents=True, exist_ok=True)

        for p in existing:
            shutil.copy2(p, dest / p.name)

        print(f"Архив сохранён: {dest}")

    removed = []

    for p in existing:
        p.unlink()
        removed.append(p)

    return removed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Сброс DEMO-трейдов обеих стратегий"
    )

    parser.add_argument("--archive", action="store_true")
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--force", action="store_true")

    args = parser.parse_args()

    if bot_looks_running() and not args.force:
        print(
            "Бот, похоже, запущен. "
            "Останови main.py и повтори."
        )
        return 1

    if not args.yes:
        answer = input(
            f"Удалить историю обеих стратегий "
            f"и сбросить баланс до "
            f"{DEMO_START_BALANCE_USDT:g} USDT? [y/N] "
        )

        if answer.strip().lower() not in ("y", "yes", "д", "да"):
            print("Отменено.")
            return 0

    removed = reset_trades(archive=args.archive)

    for p in removed:
        print(f"Удалён: {p}")

    if not removed:
        print("Нечего удалять, история уже пуста.")

    print(
        f"Готово. Стартовый баланс: "
        f"{DEMO_START_BALANCE_USDT:g} USDT."
    )

    print("История обычной стратегии и Time Position очищена.")

    return 0


if __name__ == "__main__":
    sys.exit(main())

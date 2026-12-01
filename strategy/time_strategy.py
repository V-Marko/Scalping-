"""
Временная стратегия выхода (time exit).

Правило:
  * вход происходит как раньше (по стене в стакане);
  * каждые CHECK_INTERVAL секунд (15, 30, 45, ...) смотрим чистый результат
    позиции:  PnL - комиссия входа - комиссия выхода  (net);
  * net > MIN_NET  -> закрываем в плюс              (TIME_TP);
  * net <= MIN_NET -> ждём следующую проверку;
  * прошло MAX_HOLD секунд (60) -> закрываем в любом случае (TIME_STOP).

Модуль ничего не знает про биржу и DemoTrader: он только принимает решение.
Расчёт net (с проскальзыванием и комиссией выхода) делает DemoTrader,
чтобы решение совпадало с реальным результатом закрытия.
"""
from __future__ import annotations

from dataclasses import dataclass

from config import (
    TIME_CHECK_INTERVAL_SEC, TIME_MAX_HOLD_SEC, TIME_MIN_NET_USDT,
)

TIME_TP = "TIME_TP"
TIME_STOP = "TIME_STOP"


@dataclass
class TimeDecision:
    reason: str | None      # None -> продолжаем держать позицию
    check_index: int        # номер последней обработанной проверки


class TimeStrategy:
    def __init__(self,
                 check_interval: float = TIME_CHECK_INTERVAL_SEC,
                 max_hold: float = TIME_MAX_HOLD_SEC,
                 min_net: float = TIME_MIN_NET_USDT):
        self.check_interval = check_interval
        self.max_hold = max_hold
        self.min_net = min_net

    def decide(self, elapsed: float, last_check_index: int, net_pnl: float) -> TimeDecision:
        """
        elapsed          - секунд с момента входа
        last_check_index - сколько проверок уже сделано (0 при открытии)
        net_pnl          - PnL позиции после ВСЕХ комиссий, если закрыть прямо сейчас
        """
        index = int(elapsed // self.check_interval)

        # Ещё не наступила очередная контрольная точка и время не вышло.
        if index <= last_check_index and elapsed < self.max_hold:
            return TimeDecision(None, last_check_index)

        if net_pnl > self.min_net:
            return TimeDecision(TIME_TP, index)
        if elapsed >= self.max_hold:
            return TimeDecision(TIME_STOP, index)
        return TimeDecision(None, index)   # в минусе - ждём следующую проверку

    def seconds_left(self, elapsed: float) -> float:
        return max(0.0, self.max_hold - elapsed)

from .orderbook_imbalance import OrderBookImbalance
from .wall_reversal import WallReversal
from .wall_breakout import WallBreakout
from .liquidity_sweep import LiquiditySweep


class StrategyRegistry:
    def __init__(self):
        self.strategies = {
            "orderbook_imbalance": OrderBookImbalance(),
            "wall_reversal": WallReversal(),
            "wall_breakout": WallBreakout(),
            "liquidity_sweep": LiquiditySweep(),
        }
        self.enabled = set(self.strategies)

    def enable(self, name: str, state: bool = True):
        if name not in self.strategies:
            raise KeyError(f"Unknown strategy: {name}")
        if state:
            self.enabled.add(name)
        else:
            self.enabled.discard(name)

    def analyze(self, book):
        signals = []
        for name in tuple(self.enabled):
            signal = self.strategies[name].analyze(book)
            if signal:
                signals.append(signal)
        return signals

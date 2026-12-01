from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import uuid

from config import (
    DEMO_MARGIN_USDT, DEMO_LEVERAGE,
    DEMO_TP_PCT, DEMO_SL_PCT, DEMO_MIN_TP_TICKS,
    STOP_BUFFER_TICKS, TAKER_FEE_RATE, SLIPPAGE_TICKS_PER_SIDE,
)
from core.models import Instrument, Wall, Signal


@dataclass
class RiskPlan:
    entry: float
    take_profit: float
    stop_loss: float
    quantity: float
    estimated_fees: float
    estimated_slippage: float
    expected_net_tp: float
    allowed: bool
    reason: str


class RiskManager:
    """Builds paper-trade levels; this module never sends exchange orders."""

    def __init__(self):
        self.fee_rate = TAKER_FEE_RATE
        self.slippage_ticks_per_side = SLIPPAGE_TICKS_PER_SIDE
        self.margin = DEMO_MARGIN_USDT
        self.leverage = DEMO_LEVERAGE

    @staticmethod
    def _round_tick(price: float, tick: float) -> float:
        if tick <= 0:
            return price
        d_price, d_tick = Decimal(str(price)), Decimal(str(tick))
        units = (d_price / d_tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return float(units * d_tick)

    def build_plan(self, side: str, entry: float, wall: Wall, instrument: Instrument) -> RiskPlan:
        tick = instrument.tick_size
        entry = self._round_tick(entry, tick)
        notional = self.margin * self.leverage
        qty = notional / entry if entry > 0 else 0.0

        # Дистанции в процентах от цены, но не меньше DEMO_MIN_TP_TICKS тиков.
        min_dist = DEMO_MIN_TP_TICKS * tick
        tp_dist = max(entry * DEMO_TP_PCT / 100.0, min_dist)
        sl_dist = max(entry * DEMO_SL_PCT / 100.0, min_dist) if DEMO_SL_PCT > 0 else None

        if side == "LONG":
            tp = entry + tp_dist
            sl = entry - sl_dist if sl_dist is not None else wall.low_price - STOP_BUFFER_TICKS * tick
            gross_tp = (tp - entry) * qty
        else:
            tp = entry - tp_dist
            sl = entry + sl_dist if sl_dist is not None else wall.high_price + STOP_BUFFER_TICKS * tick
            gross_tp = (entry - tp) * qty

        fees = notional * self.fee_rate * 2
        slippage_cost = tick * self.slippage_ticks_per_side * 2 * qty
        expected_net = gross_tp - fees - slippage_cost
        valid_geometry = (
            sl > 0 and ((side == "LONG" and sl < entry < tp)
                        or (side == "SHORT" and tp < entry < sl))
        )
        allowed = expected_net > 0 and valid_geometry
        reason = "OK" if allowed else "TP net of estimated fees/slippage is not positive or SL geometry is invalid"
        return RiskPlan(
            entry=entry, take_profit=self._round_tick(tp, tick),
            stop_loss=self._round_tick(sl, tick), quantity=qty,
            estimated_fees=fees, estimated_slippage=slippage_cost,
            expected_net_tp=expected_net, allowed=allowed, reason=reason,
        )

    def make_signal(self, side: str, wall: Wall, entry: float,
                    instrument: Instrument, now: float, spread: float = 0.0) -> Signal | None:
        plan = self.build_plan(side, entry, wall, instrument)
        spread_pct = spread / entry * 100.0 if entry > 0 else 0.0
        if not plan.allowed:
            return None
        wall_distance = abs(plan.entry - wall.center_price)
        wall_distance_pct = (wall_distance / plan.entry * 100.0) if plan.entry > 0 else 0.0
        return Signal(
            signal_id=uuid.uuid4().hex,
            wall_id=wall.wall_id,
            symbol=wall.symbol,
            side=side,
            entry_price=plan.entry,
            take_profit=plan.take_profit,
            stop_loss=plan.stop_loss,
            tick_size=instrument.tick_size,
            timestamp=now,
            wall_strength=wall.strength,
            wall_lifetime=wall.lifetime,
            absorption_ratio=wall.absorption_ratio,
            wall_initial_notional=wall.initial_notional or wall.notional,
            wall_peak_notional=max(wall.peak_notional, wall.notional),
            wall_absorption_notional=wall.absorption_notional,
            wall_absorption_qty=wall.absorption_qty,
            entry_spread=spread,
            spread_pct=spread_pct,
            expected_fees=plan.estimated_fees,
            expected_slippage=plan.estimated_slippage,
            expected_net_profit=plan.expected_net_tp,
            wall_distance=wall_distance,
            wall_distance_pct=wall_distance_pct,
            reason=(f"{wall.side} wall; age={wall.lifetime:.0f}s; "
                    f"strength={wall.strength:.1f}x; stability={wall.stability_ratio:.0%}; "
                    f"absorption={wall.absorption_ratio:.1%}/{wall.absorption_trade_count} trades; "
                    f"replenishment={wall.replenish_ratio:.1%}; "
                    f"spread={spread_pct:.5f}%; fees={plan.estimated_fees:.6f}; "
                    f"slippage={plan.estimated_slippage:.6f}; "
                    f"wall_distance={wall_distance_pct:.5f}%; "
                    f"expected net={plan.expected_net_tp:+.6f} USDT"),
        )
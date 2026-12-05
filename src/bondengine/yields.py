"""Street-convention price/yield analytics.

DF_i = (1 + y/f) ** -(w + n_i), where w is the unexpired fraction of the
current coupon period and n_i counts whole periods after the next coupon.
A bond in its final period uses the same compounding (no money-market
simple-interest override).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from .cashflows import accrued_interest, build_schedule, future_flows
from .daycount import day_count, year_fraction
from .errors import PricingError
from .instrument import Bond
from .solver import solve_decreasing


@dataclass(frozen=True)
class FlowSet:
    """Cash flows as (periods from settlement, amount), ready for discounting."""

    exponents: tuple[float, ...]
    amounts: tuple[float, ...]
    frequency: int
    accrued: float
    face_outstanding: float

    def dirty_and_derivatives(self, y: float) -> tuple[float, float, float]:
        """Dirty price, dP/dy and d2P/dy2 at yield y."""
        f = self.frequency
        base = 1.0 + y / f
        if base <= 0:
            raise PricingError("yield implies a non-positive discount base")
        log_base = math.log(base)
        p, d1, d2 = [], [], []
        for n, amount in zip(self.exponents, self.amounts):
            pv = amount * math.exp(-n * log_base)
            p.append(pv)
            d1.append(-n * pv)
            d2.append(n * (n + 1.0) * pv)
        return (
            math.fsum(p),
            math.fsum(d1) / (f * base),
            math.fsum(d2) / (f * base) ** 2,
        )


def _remaining_fraction(bond: Bond, period, settlement: date) -> float:
    """Unexpired fraction of the current period, measured in regular periods."""
    if bond.day_count in ("30/360", "30E/360"):
        total = day_count(period.start, period.end, bond.day_count)
        elapsed = day_count(period.start, settlement, bond.day_count)
        return (total - elapsed) / (360 / bond.frequency)
    if bond.day_count == "ACT/ACT.ICMA":
        return bond.frequency * year_fraction(
            settlement, period.end, bond.day_count, period.ref_start, period.ref_end, bond.frequency
        )
    return (period.end - settlement).days / (period.ref_end - period.ref_start).days


def flow_set(
    bond: Bond, settlement: date, curve=None, redeem: tuple[date, float] | None = None
) -> FlowSet:
    """Cash flows to maturity, or to a workout (date, clean price % of par)."""
    flows = future_flows(bond, settlement, curve)
    first = flows[0][0]
    w = _remaining_fraction(bond, first, settlement)
    exponents, amounts = [], []
    for i, (period, coupon, principal) in enumerate(flows):
        n = w + i
        if redeem and period.end >= redeem[0]:
            workout, price = redeem
            outstanding = period.outstanding
            if period.end == workout:  # coupon in full, then redeem what is left
                cash = coupon + principal + (outstanding - principal) * price / 100.0
            else:  # exercise inside a period: accrued coupon plus redemption
                part = year_fraction(
                    period.start, workout, bond.day_count,
                    period.ref_start, period.ref_end, bond.frequency,
                )
                cash = coupon * part / period.accrual + outstanding * price / 100.0
                n -= _remaining_fraction(bond, period, workout)
            exponents.append(n)
            amounts.append(cash)
            break
        exponents.append(n)
        amounts.append(coupon + principal)
    current = next(p for p in build_schedule(bond) if p.end > settlement)
    return FlowSet(
        tuple(exponents), tuple(amounts), bond.frequency,
        accrued_interest(bond, settlement, curve), current.outstanding,
    )


def price_from_yield(flows: FlowSet, y: float) -> float:
    """Clean price per 100 of outstanding principal."""
    dirty = flows.dirty_and_derivatives(y)[0]
    return (dirty - flows.accrued) * 100.0 / flows.face_outstanding


def yield_from_price(flows: FlowSet, clean_price: float) -> float:
    if not math.isfinite(clean_price) or clean_price <= 0:
        raise PricingError("price must be a positive finite number")
    target = clean_price * flows.face_outstanding / 100.0 + flows.accrued
    f = flows.frequency
    return solve_decreasing(
        lambda y: flows.dirty_and_derivatives(y)[:2], target,
        lo=-0.5 * f, hi=10.0, guess=0.05,
    )


def risk_measures(flows: FlowSet, y: float) -> dict[str, float]:
    dirty, d1, d2 = flows.dirty_and_derivatives(y)
    modified = -d1 / dirty
    return {
        "modified_duration": modified,
        "macaulay_duration": modified * (1.0 + y / flows.frequency),
        "convexity": d2 / dirty,
        "dv01": -d1 * 1e-4 * 100.0 / flows.face_outstanding,
    }


def workout_yields(bond: Bond, settlement: date, clean_price: float, curve=None) -> dict:
    """Yield to maturity, to each call and put, and yield-to-worst.

    Yield-to-worst covers only the issuer's choices (calls and maturity); puts
    are the holder's option and are reported separately.
    """
    ytm = yield_from_price(flow_set(bond, settlement, curve), clean_price)
    result = {"ytm": ytm, "ytc": [], "ytp": []}
    worst, worst_date = ytm, bond.maturity
    for key, schedule in (("ytc", bond.calls), ("ytp", bond.puts)):
        for when, price in schedule:
            if when <= settlement:
                continue
            y = yield_from_price(flow_set(bond, settlement, curve, (when, price)), clean_price)
            result[key].append({"date": when.isoformat(), "price": price, "yield": y})
            if key == "ytc" and y < worst:
                worst, worst_date = y, when
    result["ytw"] = worst
    result["ytw_date"] = worst_date.isoformat()
    return result

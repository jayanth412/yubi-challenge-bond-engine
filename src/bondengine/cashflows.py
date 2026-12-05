"""Schedule generation and cash-flow projection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from .dates import add_months, is_month_end
from .daycount import year_fraction
from .errors import PricingError
from .instrument import Bond


@dataclass(frozen=True)
class Period:
    start: date  # accrual start (unadjusted)
    end: date  # accrual end (unadjusted)
    ref_start: date  # regular period used by ACT/ACT ICMA
    ref_end: date
    pay_date: date
    outstanding: float  # principal accruing during the period
    principal: float  # principal repaid on pay_date
    rate: float  # fixed coupon rate (unused for floaters)
    accrual: float  # year fraction


def accrual_boundaries(bond: Bond) -> list[date]:
    """Coupon boundaries rolled backwards from maturity.

    Rolling backwards puts any irregular period at the front, which is the
    market default.
    """
    months = 12 // bond.frequency
    eom = bond.end_of_month and is_month_end(bond.maturity)
    stop = bond.first_coupon or bond.issue_date
    dates = []
    i = 0
    while True:
        d = add_months(bond.maturity, -months * i, eom)
        if d <= stop:
            break
        dates.append(d)
        i += 1
    if bond.first_coupon:
        if d != bond.first_coupon:
            raise PricingError("first_coupon is not on the coupon cycle implied by maturity")
        dates.append(bond.first_coupon)
    dates.append(bond.issue_date)
    return dates[::-1]


@lru_cache(maxsize=4096)
def build_schedule(bond: Bond) -> tuple[Period, ...]:
    """Schedule for a term sheet. Cached: a Bond is immutable and hashable."""
    bounds = accrual_boundaries(bond)
    months = 12 // bond.frequency
    eom = bond.end_of_month and is_month_end(bond.maturity)
    coupon_dates = set(bounds[1:])
    repayments = dict(bond.amortization)
    for d in repayments:
        if d not in coupon_dates:
            raise PricingError(f"amortization date {d} is not a coupon date")
    for d, _ in bond.step_ups:
        if d not in coupon_dates:
            raise PricingError(f"step-up date {d} is not a coupon date")

    periods = []
    outstanding = bond.face
    rate = bond.coupon
    steps = list(bond.step_ups)
    for index, (start, end) in enumerate(zip(bounds, bounds[1:])):
        while steps and steps[0][0] <= start:
            rate = steps.pop(0)[1]
        # Reference period: the regular period ending at `end` (front stubs).
        ref_end = end
        ref_start = add_months(end, -months, eom) if index == 0 else start
        accrual = year_fraction(start, end, bond.day_count, ref_start, ref_end, bond.frequency)
        if end == bond.maturity:
            principal = outstanding
        else:
            principal = min(outstanding, bond.face * repayments.get(end, 0.0) / 100.0)
        periods.append(
            Period(
                start, end, ref_start, ref_end,
                bond.calendar.adjust(end, bond.business_day),
                outstanding, principal, rate, accrual,
            )
        )
        outstanding -= principal
        if outstanding <= bond.face * 1e-12 and end != bond.maturity:
            break  # fully repaid early
    return tuple(periods)


def coupon_amount(bond: Bond, period: Period, curve=None) -> float:
    """Coupon cash for a period; floaters project the simple forward off the curve."""
    if bond.floating_spread is None:
        return period.outstanding * period.rate * period.accrual
    if curve is None:
        raise PricingError("floating-rate bonds need a curve")
    if period.start < curve.as_of:
        # The current period was fixed before the curve date; `coupon` holds that fixing.
        return period.outstanding * (bond.coupon + bond.floating_spread) * period.accrual
    forward = (curve.discount(period.start) / curve.discount(period.end) - 1.0) / period.accrual
    return period.outstanding * max(forward + bond.floating_spread, 0.0) * period.accrual


def accrued_interest(bond: Bond, settlement: date, curve=None) -> float:
    for p in build_schedule(bond):
        if p.start <= settlement < p.end:
            elapsed = year_fraction(
                p.start, settlement, bond.day_count, p.ref_start, p.ref_end, bond.frequency
            )
            return coupon_amount(bond, p, curve) * elapsed / p.accrual if p.accrual else 0.0
    return 0.0


def future_flows(bond: Bond, settlement: date, curve=None) -> list[tuple[Period, float, float]]:
    """(period, coupon, principal) for every payment strictly after settlement."""
    if settlement >= bond.maturity:
        raise PricingError("settlement is on or after maturity")
    if settlement < bond.issue_date:
        raise PricingError("settlement is before issue date")
    flows = [
        (p, coupon_amount(bond, p, curve), p.principal)
        for p in build_schedule(bond)
        if p.end > settlement
    ]
    if not flows:
        raise PricingError("no cash flows remain after settlement")
    return flows

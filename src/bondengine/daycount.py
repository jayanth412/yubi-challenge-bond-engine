"""Day-count fractions.

ACT/ACT ICMA is defined relative to a regular coupon period, so it takes the
reference period and frequency; irregular (stub) periods are split into
quasi-coupon periods as ICMA Rule 251 requires.
"""

from __future__ import annotations

import calendar
from datetime import date

from .dates import add_months, is_month_end
from .errors import PricingError

CONVENTIONS = ("30/360", "30E/360", "ACT/360", "ACT/365F", "ACT/ACT.ISDA", "ACT/ACT.ICMA")


def day_count(start: date, end: date, convention: str) -> int:
    """Number of days between two dates as counted by the convention."""
    if convention in ("30/360", "30E/360"):
        d1, d2 = start.day, end.day
        if convention == "30/360":  # US bond basis (ISDA 2006 4.16(f))
            d1 = min(d1, 30)
            if d2 == 31 and d1 == 30:
                d2 = 30
        else:
            d1, d2 = min(d1, 30), min(d2, 30)
        return 360 * (end.year - start.year) + 30 * (end.month - start.month) + d2 - d1
    return (end - start).days


def year_fraction(
    start: date,
    end: date,
    convention: str,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
) -> float:
    if convention not in CONVENTIONS:
        raise PricingError(f"unknown day count: {convention!r}")
    if end < start:
        raise PricingError("day count end precedes start")
    if start == end:
        return 0.0
    if convention in ("30/360", "30E/360", "ACT/360"):
        return day_count(start, end, convention) / 360.0
    if convention == "ACT/365F":
        return (end - start).days / 365.0
    if convention == "ACT/ACT.ISDA":
        return _act_act_isda(start, end)
    if ref_start is None or ref_end is None or not frequency:
        raise PricingError("ACT/ACT.ICMA needs a reference period and frequency")
    return _act_act_icma(start, end, ref_start, ref_end, frequency)


def _act_act_isda(start: date, end: date) -> float:
    total = 0.0
    for year in range(start.year, end.year + 1):
        lo = max(start, date(year, 1, 1))
        hi = end if year == end.year else date(year + 1, 1, 1)
        total += (hi - lo).days / (366 if calendar.isleap(year) else 365)
    return total


def _act_act_icma(start: date, end: date, ref_start: date, ref_end: date, frequency: int) -> float:
    """Sum over quasi-coupon periods anchored on the reference period."""
    months = 12 // frequency
    eom = is_month_end(ref_end)

    def quasi(i: int) -> date:  # quasi(0) == ref_end, quasi(-1) == ref_start
        if i == 0:
            return ref_end
        if i == -1:
            return ref_start
        if i > 0:
            return add_months(ref_end, months * i, eom)
        return add_months(ref_start, months * (i + 1), eom)

    i = 0
    while quasi(i - 1) > start:
        i -= 1
    total = 0.0
    while quasi(i - 1) < end:
        q0, q1 = quasi(i - 1), quasi(i)
        overlap = (min(end, q1) - max(start, q0)).days
        if overlap > 0:
            total += overlap / (frequency * (q1 - q0).days)
        i += 1
    return total

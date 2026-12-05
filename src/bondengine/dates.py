"""Calendar arithmetic, holiday calendars and business-day rolling."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from .errors import PricingError


def is_month_end(d: date) -> bool:
    return d.day == calendar.monthrange(d.year, d.month)[1]


def add_months(d: date, months: int, end_of_month: bool = False) -> date:
    """Shift by whole months, clamping to the month length.

    Always shift from a fixed anchor (not from the previous result), otherwise
    a 31st decays to a 28th after the first February.
    """
    year, month0 = divmod(d.year * 12 + d.month - 1 + months, 12)
    last = calendar.monthrange(year, month0 + 1)[1]
    day = last if end_of_month and is_month_end(d) else min(d.day, last)
    return date(year, month0 + 1, day)


@dataclass(frozen=True)
class Calendar:
    holidays: frozenset[date] = frozenset()

    def is_business_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def adjust(self, d: date, convention: str) -> date:
        if convention == "unadjusted":
            return d
        if convention == "following":
            return self._roll(d, 1)
        if convention == "preceding":
            return self._roll(d, -1)
        if convention == "modified_following":
            rolled = self._roll(d, 1)
            return rolled if rolled.month == d.month else self._roll(d, -1)
        raise PricingError(f"unknown business day convention: {convention!r}")

    def _roll(self, d: date, step: int) -> date:
        while not self.is_business_day(d):
            d += timedelta(days=step)
        return d

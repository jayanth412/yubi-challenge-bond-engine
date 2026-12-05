"""Term sheet model: immutable, validated on construction."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from .dates import Calendar
from .daycount import CONVENTIONS
from .errors import PricingError

FREQUENCIES = (1, 2, 4, 12)
MAX_TENOR_YEARS = 100
MAX_OPTION_DATES = 100  # each needs its own yield solve


def require_finite(name: str, value: float, lo: float, hi: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PricingError(f"{name} must be a number")
    if not (lo <= value <= hi) or not math.isfinite(value):
        raise PricingError(f"{name}={value} outside [{lo}, {hi}]")


@dataclass(frozen=True)
class Bond:
    issue_date: date
    maturity: date
    coupon: float  # annual rate (0.08 = 8%); initial rate for step-ups
    frequency: int = 2
    day_count: str = "30/360"
    face: float = 100.0
    business_day: str = "unadjusted"  # applies to payment dates only
    end_of_month: bool = True
    first_coupon: date | None = None  # set for an irregular first period
    step_ups: tuple[tuple[date, float], ...] = ()  # (effective date, new rate)
    amortization: tuple[tuple[date, float], ...] = ()  # (coupon date, % of face repaid)
    calls: tuple[tuple[date, float], ...] = ()  # (exercise date, clean price % of par)
    puts: tuple[tuple[date, float], ...] = ()
    floating_spread: float | None = None  # set => coupon = curve forward + spread
    holidays: frozenset[date] = frozenset()

    def __post_init__(self) -> None:
        if self.maturity <= self.issue_date:
            raise PricingError("maturity must be after issue date")
        if self.maturity.year - self.issue_date.year > MAX_TENOR_YEARS:
            raise PricingError(f"tenor above {MAX_TENOR_YEARS} years")
        if self.frequency not in FREQUENCIES:
            raise PricingError(f"frequency must be one of {FREQUENCIES}")
        if self.day_count not in CONVENTIONS:
            raise PricingError(f"unknown day count: {self.day_count!r}")
        Calendar().adjust(date(2000, 1, 3), self.business_day)  # validates the name
        require_finite("coupon", self.coupon, 0.0, 1.0)
        require_finite("face", self.face, 1e-6, 1e12)
        if self.floating_spread is not None:
            require_finite("floating_spread", self.floating_spread, -0.5, 0.5)
            if self.calls or self.puts:
                raise PricingError("optionality on floating-rate bonds is not supported")
        if self.first_coupon and not (self.issue_date < self.first_coupon <= self.maturity):
            raise PricingError("first_coupon must lie in (issue_date, maturity]")
        for name, rows, hi in (
            ("step_ups", self.step_ups, 1.0),
            ("amortization", self.amortization, 100.0),
            ("calls", self.calls, 1000.0),
            ("puts", self.puts, 1000.0),
        ):
            previous = self.issue_date
            for when, value in rows:
                if not (previous < when <= self.maturity):
                    raise PricingError(f"{name} dates must be increasing, within the bond life")
                require_finite(name, value, 0.0, hi)
                previous = when
        if sum(pct for _, pct in self.amortization) > 100.0 + 1e-9:
            raise PricingError("amortization exceeds 100% of face")
        if len(self.calls) > MAX_OPTION_DATES or len(self.puts) > MAX_OPTION_DATES:
            raise PricingError(f"at most {MAX_OPTION_DATES} call or put dates")
        call_price = dict(self.calls)
        for when, price in self.puts:
            if when in call_price and price > call_price[when]:
                raise PricingError("put price above call price on the same date")

    @property
    def calendar(self) -> Calendar:
        return Calendar(self.holidays)

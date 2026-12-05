"""Immutable discount curve: log-linear discount factors, flat-forward tails."""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date

from .errors import PricingError
from .instrument import require_finite


@dataclass(frozen=True)
class Curve:
    """Zero curve with continuously compounded rates on ACT/365F time."""

    as_of: date
    times: tuple[float, ...]
    zeros: tuple[float, ...]

    def __post_init__(self) -> None:
        if not self.times or len(self.times) != len(self.zeros):
            raise PricingError("curve needs matching, non-empty times and rates")
        if len(self.times) > 1000:
            raise PricingError("curve has too many pillars")
        previous = 0.0
        for t, z in zip(self.times, self.zeros):
            require_finite("curve time", t, 1e-6, 200.0)
            require_finite("zero rate", z, -0.5, 2.0)
            if t <= previous:
                raise PricingError("curve times must be strictly increasing")
            previous = t

    @property
    def curve_id(self) -> str:
        """Content hash, echoed in every response so a price can be reproduced."""
        payload = repr((self.as_of.isoformat(), self.times, self.zeros)).encode()
        return hashlib.sha256(payload).hexdigest()[:16]

    def time(self, d: date) -> float:
        return (d - self.as_of).days / 365.0

    def discount_t(self, t: float) -> float:
        if t <= 0.0:
            return 1.0
        times, zeros = self.times, self.zeros
        i = bisect_left(times, t)
        if i == 0:
            return math.exp(-zeros[0] * t)
        if i == len(times):  # extrapolate the last forward rate
            if len(times) == 1:
                return math.exp(-zeros[0] * t)
            i -= 1
        t0, t1 = times[i - 1], times[i]
        y0, y1 = zeros[i - 1] * t0, zeros[i] * t1  # -log DF at the pillars
        return math.exp(-(y0 + (y1 - y0) * (t - t0) / (t1 - t0)))

    def discount(self, d: date) -> float:
        return self.discount_t(self.time(d))

    def shifted(self, bump) -> "Curve":
        """New curve with `bump(t)` added to each pillar zero rate."""
        return Curve(self.as_of, self.times, tuple(z + bump(t) for t, z in zip(self.times, self.zeros)))


def bootstrap_par(as_of: date, par_yields: list[tuple[float, float]], frequency: int = 2) -> Curve:
    """Bootstrap zero rates from par yields given as (tenor years, par rate).

    Each tenor must be a multiple of the coupon period. Intermediate coupon
    dates are interpolated with the same rule the curve uses, and the new
    pillar is solved by bisection so every input reprices to par.
    """
    if frequency not in (1, 2, 4, 12):
        raise PricingError("unsupported par frequency")
    if not par_yields:
        raise PricingError("no par yields supplied")
    times: list[float] = []
    zeros: list[float] = []
    for tenor, par in par_yields:
        require_finite("tenor", tenor, 1.0 / frequency, 100.0)
        require_finite("par yield", par, -0.1, 1.0)
        n = round(tenor * frequency)
        if abs(n - tenor * frequency) > 1e-9:
            raise PricingError("par tenor must be a multiple of the coupon period")
        if times and tenor <= times[-1]:
            raise PricingError("par tenors must be strictly increasing")

        def price_error(z: float) -> float:
            trial = Curve(as_of, tuple(times) + (tenor,), tuple(zeros) + (z,))
            coupons = math.fsum(trial.discount_t(k / frequency) for k in range(1, n + 1))
            return par / frequency * coupons + trial.discount_t(tenor) - 1.0

        lo, hi = -0.5, 2.0
        if price_error(lo) < 0 or price_error(hi) > 0:
            raise PricingError(f"cannot bootstrap tenor {tenor}")
        for _ in range(100):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if price_error(mid) > 0 else (lo, mid)
        times.append(float(tenor))
        zeros.append(0.5 * (lo + hi))
    return Curve(as_of, tuple(times), tuple(zeros))

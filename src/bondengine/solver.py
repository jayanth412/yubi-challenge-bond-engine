"""Bracketed Newton root finder: Newton speed with bisection's guarantee."""

from __future__ import annotations

from .errors import PricingError


def solve_decreasing(f_df, target: float, lo: float, hi: float, guess: float) -> float:
    """Solve f(x) == target for a strictly decreasing f; f_df returns (f, f')."""
    f_lo = f_df(lo)[0]
    f_hi = f_df(hi)[0]
    if not (f_hi <= target <= f_lo):
        raise PricingError(f"value {target:.6g} is unattainable for rates in [{lo:.4g}, {hi:.4g}]")
    x = min(max(guess, lo), hi)
    for _ in range(200):
        value, slope = f_df(x)
        error = value - target
        if error > 0:
            lo = x
        else:
            hi = x
        if abs(error) <= 1e-12 * max(1.0, abs(target)):
            return x
        step = x - error / slope if slope < 0 else lo
        x_new = step if lo < step < hi else 0.5 * (lo + hi)
        if abs(x_new - x) <= 1e-15:
            return x_new
        x = x_new
    raise PricingError("root finder failed to converge")

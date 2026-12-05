"""Curve-based valuation: present value, option value, spreads, curve risk."""

from __future__ import annotations

import math
from datetime import date

from .cashflows import accrued_interest, build_schedule, future_flows
from .errors import PricingError
from .instrument import Bond
from .lattice import DEFAULT_STEPS, Lattice, lattice_inputs
from .solver import solve_decreasing

BUMP = 1e-4


def curve_dirty(bond: Bond, settlement: date, curve, spread: float = 0.0) -> float:
    """Option-free PV at settlement with a continuous spread over the curve."""
    t0 = curve.time(settlement)
    if t0 < 0:
        raise PricingError("settlement precedes the curve date")
    df0 = curve.discount_t(t0)
    return math.fsum(
        (coupon + principal)
        * curve.discount(p.pay_date) / df0
        * math.exp(-spread * (curve.time(p.pay_date) - t0))
        for p, coupon, principal in future_flows(bond, settlement, curve)
    )


def _has_live_options(bond: Bond, settlement: date) -> bool:
    return any(settlement < d < bond.maturity for d, _ in bond.calls + bond.puts)


def dirty_value(
    bond: Bond, settlement: date, curve, spread: float = 0.0,
    volatility: float = 0.01, steps: int = DEFAULT_STEPS,
) -> float:
    """Model value including embedded options; closed-form when there are none."""
    if not _has_live_options(bond, settlement):
        return curve_dirty(bond, settlement, curve, spread)
    lattice = Lattice(curve, settlement, bond.maturity, volatility, steps)
    flows, exercises = lattice_inputs(bond, settlement, curve)
    # A business-day roll can push the last payment past maturity; it is still
    # booked at the final node with its exact discount factor.
    return lattice.price(flows, exercises, spread, curve)


def _outstanding(bond: Bond, settlement: date) -> float:
    return next(p for p in build_schedule(bond) if p.end > settlement).outstanding


def implied_spread(
    bond: Bond, settlement: date, curve, clean_price: float,
    volatility: float = 0.01, steps: int = DEFAULT_STEPS,
) -> float:
    """Z-spread for option-free bonds, option-adjusted spread otherwise."""
    if not math.isfinite(clean_price) or clean_price <= 0:
        raise PricingError("price must be a positive finite number")
    target = clean_price * _outstanding(bond, settlement) / 100.0 + accrued_interest(bond, settlement, curve)

    if _has_live_options(bond, settlement):
        lattice = Lattice(curve, settlement, bond.maturity, volatility, steps)
        flows, exercises = lattice_inputs(bond, settlement, curve)

        def value(s: float) -> float:
            return lattice.price(flows, exercises, s, curve)
    else:
        def value(s: float) -> float:
            return curve_dirty(bond, settlement, curve, s)

    def value_and_slope(s: float):
        v = value(s)
        return v, (value(s + 1e-6) - v) / 1e-6

    return solve_decreasing(value_and_slope, target, lo=-0.3, hi=3.0, guess=0.01)


def key_rate_weights(keys: tuple[float, ...], index: int):
    """Triangular bump around keys[index]; the weights over all keys sum to 1."""
    def weight(t: float) -> float:
        k = keys[index]
        if t == k:
            return 1.0
        if t < k:
            if index == 0:
                return 1.0
            left = keys[index - 1]
            return max((t - left) / (k - left), 0.0)
        if index == len(keys) - 1:
            return 1.0
        right = keys[index + 1]
        return max((right - t) / (right - k), 0.0)

    return weight


def curve_risk(
    bond: Bond, settlement: date, curve, spread: float = 0.0,
    volatility: float = 0.01, steps: int = DEFAULT_STEPS, key_rates: bool = True,
) -> dict:
    """Effective duration/convexity and key-rate durations by full revaluation."""
    def value(c) -> float:
        return dirty_value(bond, settlement, c, spread, volatility, steps)

    base = value(curve)
    if base <= 1e-12:
        raise PricingError("value too close to zero to compute durations")
    up = value(curve.shifted(lambda t: BUMP))
    down = value(curve.shifted(lambda t: -BUMP))
    result = {
        "effective_duration": (down - up) / (2 * base * BUMP),
        "effective_convexity": (up + down - 2 * base) / (base * BUMP**2),
    }
    if key_rates:
        keys = curve.times
        krd = {}
        for i, key in enumerate(keys):
            w = key_rate_weights(keys, i)
            hi = value(curve.shifted(lambda t: BUMP * w(t)))
            lo = value(curve.shifted(lambda t: -BUMP * w(t)))
            krd[f"{key:g}Y"] = (lo - hi) / (2 * base * BUMP)
        result["key_rate_durations"] = krd
    return result

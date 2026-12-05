"""Price elasticity of demand and elasticity-aware quoting.

Demand model (buy side, price per 100):  Q(p) = Q_ref * exp(-k * (p - p_ref)).
Point elasticity is (dQ/dp)*(p/Q) = -k*p. k is estimated by least squares of
ln(quantity) on price. A seller with unit cost c maximises (p - c)*Q(p) at
p* = c + 1/k.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .errors import PricingError
from .instrument import require_finite


@dataclass(frozen=True)
class DemandModel:
    k: float
    ref_price: float
    ref_quantity: float
    r_squared: float

    def quantity(self, price: float) -> float:
        return self.ref_quantity * math.exp(-self.k * (price - self.ref_price))

    def elasticity(self, price: float) -> float:
        return -self.k * price


def fit_demand(observations: list[tuple[float, float]]) -> DemandModel:
    """Fit from (price, quantity) observations."""
    if len(observations) < 3:
        raise PricingError("need at least 3 demand observations")
    if len(observations) > 100_000:
        raise PricingError("too many demand observations")
    for price, quantity in observations:
        require_finite("observed price", price, 1e-6, 1e6)
        require_finite("observed quantity", quantity, 1e-9, 1e15)
    n = len(observations)
    xs = [p for p, _ in observations]
    ys = [math.log(q) for _, q in observations]
    mx, my = math.fsum(xs) / n, math.fsum(ys) / n
    sxx = math.fsum((x - mx) ** 2 for x in xs)
    if sxx <= 1e-12:
        raise PricingError("observed prices do not vary; elasticity is unidentifiable")
    slope = math.fsum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    if slope >= 0:
        raise PricingError("demand is not decreasing in price; refusing to extrapolate")
    ss_tot = math.fsum((y - my) ** 2 for y in ys)
    ss_res = math.fsum((y - my - slope * (x - mx)) ** 2 for x, y in zip(xs, ys))
    return DemandModel(-slope, mx, math.exp(my), 1.0 - ss_res / ss_tot)


def quote(
    fair_price: float, model: DemandModel, half_spread_floor: float = 0.05,
    max_markup: float = 1.0, min_r_squared: float = 0.5,
) -> dict:
    """Two-way quote around fair value.

    The ask uses the revenue-maximising markup 1/k, clamped to
    [half_spread_floor, max_markup] so a noisy fit cannot move the quote far
    from fair value. A poor fit falls back to the floor. The bid is symmetric
    at the floor.
    """
    require_finite("fair price", fair_price, 1e-6, 1e6)
    require_finite("half_spread_floor", half_spread_floor, 0.0, 100.0)
    require_finite("max_markup", max_markup, half_spread_floor, 100.0)
    reliable = model.r_squared >= min_r_squared
    markup = min(max(1.0 / model.k, half_spread_floor), max_markup) if reliable else half_spread_floor
    ask = fair_price + markup
    return {
        "bid": max(fair_price - half_spread_floor, 0.0),
        "ask": ask,
        "markup": markup,
        "elasticity_at_ask": model.elasticity(ask),
        "expected_quantity_at_ask": model.quantity(ask),
        "fit_r_squared": model.r_squared,
        "fit_reliable": reliable,
    }

"""Ho-Lee binomial short-rate lattice for callable and putable bonds.

Short rate at step i, node j (j up-moves):  r = a_i + sigma*sqrt(dt)*(2j - i).
a_i is solved in closed form by forward induction on Arrow-Debreu prices, so
the lattice reprices the input curve exactly.

Cash flows rarely fall on lattice nodes. A flow at time t in [t_i, t_i+1) is
booked at node i with value amount * DF(t)/DF(t_i). This keeps an option-free
bond exactly equal to its curve price, whatever the step count or volatility.
"""

from __future__ import annotations

import math
from datetime import date

from .cashflows import future_flows
from .daycount import year_fraction
from .errors import PricingError
from .instrument import Bond, require_finite

DEFAULT_STEPS = 200
MAX_STEPS = 2000


class Lattice:
    def __init__(self, curve, settlement: date, maturity: date, sigma: float, steps: int):
        require_finite("volatility", sigma, 0.0, 0.2)
        if not isinstance(steps, int) or not (2 <= steps <= MAX_STEPS):
            raise PricingError(f"steps must be an integer in [2, {MAX_STEPS}]")
        self.t0 = curve.time(settlement)
        if self.t0 < 0:
            raise PricingError("settlement precedes the curve date")
        self.steps = steps
        self.dt = (curve.time(maturity) - self.t0) / steps
        df0 = curve.discount_t(self.t0)
        # Discount factors seen from settlement at each node time.
        self.df = [curve.discount_t(self.t0 + i * self.dt) / df0 for i in range(steps + 1)]
        spread_step = sigma * math.sqrt(self.dt)
        self.discounts: list[list[float]] = []
        state = [1.0]  # Arrow-Debreu prices
        for i in range(steps):
            shape = [math.exp(-spread_step * (2 * j - i) * self.dt) for j in range(i + 1)]
            level = self.df[i + 1] / math.fsum(q * s for q, s in zip(state, shape))
            node_df = [level * s for s in shape]  # level == exp(-a_i * dt)
            self.discounts.append(node_df)
            flow = [0.5 * q * d for q, d in zip(state, node_df)]
            state = [flow[0]] + [flow[j - 1] + flow[j] for j in range(1, i + 1)] + [flow[i]]

    def node(self, t: float) -> int:
        return min(max(int((t - self.t0) / self.dt + 1e-9), 0), self.steps - 1)

    def price(self, flows, exercises, oas: float = 0.0, curve=None) -> float:
        """Backward induction.

        flows: (time, amount). exercises: (time, strike cash, is_call, order),
        where the strike includes accrued interest and is discounted from
        `time`. Flows dated at or before `order` are paid whether or not the
        option is used; `order` exceeds `time` when an earlier coupon's payment
        was rolled past the exercise date.
        """
        df0 = curve.discount_t(self.t0)

        def booked(t: float, amount: float, i: int) -> float:
            forward = curve.discount_t(t) / df0 / self.df[i]
            return amount * forward * math.exp(-oas * (t - self.t0 - i * self.dt))

        by_node: list[list[tuple[float, int, float, bool]]] = [[] for _ in range(self.steps)]
        for t, amount in flows:
            i = self.node(t)
            by_node[i].append((t, 1, booked(t, amount, i), False))
        for t, strike, is_call, order in exercises:
            i = self.node(order)
            by_node[i].append((order, 0, booked(t, strike, i), is_call))
        step_oas = math.exp(-oas * self.dt)

        values = [0.0] * (self.steps + 1)
        for i in range(self.steps - 1, -1, -1):
            row = self.discounts[i]
            values = [0.5 * (values[j] + values[j + 1]) * row[j] * step_oas for j in range(i + 1)]
            # Latest event first. On equal times a flow (kind 1) sorts ahead of
            # the exercise, so it is added after the min/max, i.e. never lost.
            for _, kind, amount, is_call in sorted(by_node[i], key=lambda e: (e[0], -e[1]), reverse=True):
                if kind == 1:
                    values = [v + amount for v in values]
                elif is_call:
                    values = [min(v, amount) for v in values]
                else:
                    values = [max(v, amount) for v in values]
        return values[0]


def lattice_inputs(bond: Bond, settlement: date, curve):
    """Translate a term sheet into (flows, exercises) in curve time."""
    periods = future_flows(bond, settlement, curve)
    flows = [(curve.time(p.pay_date), coupon + principal) for p, coupon, principal in periods]
    exercises = []
    for schedule, is_call in ((bond.calls, True), (bond.puts, False)):
        for when, price in schedule:
            if not (settlement < when < bond.maturity):
                continue
            for p, coupon, principal in periods:
                if p.start < when <= p.end:
                    if when == p.end:
                        strike = (p.outstanding - principal) * price / 100.0
                        t = curve.time(p.pay_date)
                    elif p.pay_date <= when:
                        # A "preceding" roll already paid this coupon (and any
                        # repayment), so no accrued interest is owed again.
                        strike = (p.outstanding - principal) * price / 100.0
                        t = curve.time(when)
                    else:
                        part = year_fraction(
                            p.start, when, bond.day_count, p.ref_start, p.ref_end, bond.frequency
                        )
                        strike = p.outstanding * price / 100.0 + coupon * part / p.accrual
                        t = curve.time(when)
                    # Coupons already earned may be paid after the exercise date
                    # (weekend or holiday roll); the option cannot cancel them.
                    earned = [curve.time(q.pay_date) for q, _, _ in periods if q.end <= when or q.pay_date <= when]
                    exercises.append((t, strike, is_call, max([t] + earned)))
                    break
    return flows, exercises

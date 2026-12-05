"""The lattice against an independent brute force.

At zero volatility rates are deterministic, so a callable bond is worth the
cheapest of "redeem on call date k" and "run to maturity", and a putable bond
the dearest. That can be summed directly, without any lattice.
"""

import unittest
from datetime import timedelta

from bondengine.analytics import curve_dirty, dirty_value
from bondengine.cashflows import build_schedule, future_flows
from bondengine.daycount import year_fraction
from bondengine.instrument import Bond

from .support import cases, random_curve


def redeemed_at(bond, settlement, curve, when, price):
    total = 0.0
    for p, coupon, principal in future_flows(bond, settlement, curve):
        if p.end <= when:
            total += (coupon + principal) * curve.discount(p.pay_date)
            if p.end == when:  # redeemed together with this coupon
                return (total + (p.outstanding - principal) * price / 100 * curve.discount(p.pay_date)) \
                    / curve.discount(settlement)
        elif p.pay_date <= when:  # coupon already paid early: redeem principal only
            total += (coupon + principal) * curve.discount(p.pay_date)
            total += (p.outstanding - principal) * price / 100 * curve.discount(when)
            return total / curve.discount(settlement)
        else:
            part = year_fraction(p.start, when, bond.day_count, p.ref_start, p.ref_end, bond.frequency)
            cash = coupon * part / p.accrual + p.outstanding * price / 100
            return (total + cash * curve.discount(when)) / curve.discount(settlement)
    raise AssertionError("exercise date beyond schedule")


class ZeroVolatilityBruteForce(unittest.TestCase):
    def check(self, kind, pick):
        checked = 0
        for rng, base, settlement in cases(500, seed=21 if kind == "calls" else 22):
            span = (base.maturity - settlement).days
            if span < 30:
                continue
            ends = [p.end for p in build_schedule(base) if settlement < p.end < base.maturity]
            chosen = set(rng.sample(ends, min(len(ends), 2)))
            chosen |= {settlement + timedelta(days=rng.randrange(1, span)) for _ in range(2)}
            schedule = tuple((d, rng.uniform(95, 108)) for d in sorted(chosen))
            bond = Bond(base.issue_date, base.maturity, base.coupon, base.frequency,
                        base.day_count, business_day=base.business_day, **{kind: schedule})
            curve = random_curve(rng, settlement)
            paths = [curve_dirty(base, settlement, curve)]
            paths += [redeemed_at(bond, settlement, curve, d, px) for d, px in schedule]
            got = dirty_value(bond, settlement, curve, 0.0, 0.0, rng.randrange(2, 150))
            self.assertAlmostEqual(got, pick(paths), places=7, msg=(bond, settlement))
            checked += 1
        self.assertGreater(checked, 400)

    def test_callable(self):
        self.check("calls", min)

    def test_putable(self):
        self.check("puts", max)


if __name__ == "__main__":
    unittest.main()

"""Properties that must hold for any instrument, checked on random inputs."""

import math
import unittest
from datetime import date, timedelta

from bondengine.analytics import curve_dirty, curve_risk, dirty_value, implied_spread
from bondengine.cashflows import accrued_interest, build_schedule
from bondengine.curve import Curve
from bondengine.instrument import Bond
from bondengine.lattice import Lattice, lattice_inputs
from bondengine.yields import flow_set, price_from_yield, risk_measures, yield_from_price

from .support import cases, random_curve

D = date
AS_OF = D(2026, 12, 4)
SETTLE = D(2026, 12, 7)


class RandomBonds(unittest.TestCase):
    def test_schedule_is_contiguous_and_repays_face(self):
        for _, bond, _s in cases(500):
            rows = build_schedule(bond)
            self.assertEqual(rows[0].start, bond.issue_date)
            self.assertEqual(rows[-1].end, bond.maturity)
            for a, b in zip(rows, rows[1:]):
                self.assertEqual(a.end, b.start)
                self.assertLess(a.start, a.end)
            self.assertAlmostEqual(math.fsum(p.principal for p in rows), bond.face, places=9)

    def test_price_yield_round_trip(self):
        for rng, bond, settlement in cases(500):
            y = rng.uniform(-0.01, 0.3)
            flows = flow_set(bond, settlement)
            price = price_from_yield(flows, y)
            self.assertAlmostEqual(yield_from_price(flows, price), y, places=8, msg=(bond, settlement))

    def test_price_decreasing_and_convex_in_yield(self):
        for _, bond, settlement in cases(300, seed=7):
            flows = flow_set(bond, settlement)
            lo, mid, hi = (price_from_yield(flows, y) for y in (0.04, 0.05, 0.06))
            self.assertGreater(lo, mid)
            self.assertGreater(mid, hi)
            self.assertGreaterEqual(lo + hi - 2 * mid, -1e-10)

    def test_analytic_risk_matches_finite_difference(self):
        h = 1e-5
        for _, bond, settlement in cases(300, seed=8):
            flows = flow_set(bond, settlement)
            down, base, up = (flows.dirty_and_derivatives(0.07 + k * h)[0] for k in (-1, 0, 1))
            risk = risk_measures(flows, 0.07)
            self.assertAlmostEqual(risk["modified_duration"], (down - up) / (2 * h * base), places=5)
            self.assertAlmostEqual(risk["convexity"], (up + down - 2 * base) / (h * h * base), delta=0.05
                                   + 1e-3 * risk["convexity"])

    def test_accrued_between_zero_and_one_coupon(self):
        for _, bond, settlement in cases(500, seed=9):
            period = next(p for p in build_schedule(bond) if p.start <= settlement < p.end)
            full = period.outstanding * period.rate * period.accrual
            # 30/360 counts can make the last day accrue marginally above the coupon.
            slack = period.outstanding * period.rate * 3 / 360
            self.assertGreaterEqual(accrued_interest(bond, settlement), 0.0)
            self.assertLessEqual(accrued_interest(bond, settlement), full + slack)

    def test_z_spread_round_trip(self):
        for rng, bond, settlement in cases(150, seed=10):
            curve = random_curve(rng, settlement)
            spread = rng.uniform(-0.01, 0.2)
            dirty = curve_dirty(bond, settlement, curve, spread)
            outstanding = bond.face
            clean = (dirty - accrued_interest(bond, settlement)) * 100 / outstanding
            self.assertAlmostEqual(implied_spread(bond, settlement, curve, clean), spread, places=8)


class CurveRisk(unittest.TestCase):
    curve = Curve(AS_OF, (0.5, 1, 2, 5, 10), (0.065, 0.066, 0.067, 0.069, 0.072))

    def test_key_rate_durations_sum_to_effective_duration(self):
        bond = Bond(D(2024, 3, 15), D(2034, 3, 15), 0.08)
        risk = curve_risk(bond, SETTLE, self.curve)
        self.assertAlmostEqual(sum(risk["key_rate_durations"].values()),
                               risk["effective_duration"], places=5)

    def test_floater_at_reset_prices_at_par(self):
        bond = Bond(AS_OF, D(2029, 12, 4), 0.0, 4, "ACT/365F", floating_spread=0.0)
        self.assertAlmostEqual(curve_dirty(bond, AS_OF, self.curve), 100.0, places=9)


class Optionality(unittest.TestCase):
    curve = CurveRisk.curve
    straight = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.09)
    dates = (D(2028, 3, 15), D(2029, 6, 1), D(2030, 3, 15))
    callable_bond = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.09,
                         calls=tuple((d, 101.0) for d in dates))
    putable_bond = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.05, puts=((D(2028, 3, 15), 100.0),))

    def value(self, bond, vol=0.01, steps=200, spread=0.0):
        return dirty_value(bond, SETTLE, self.curve, spread, vol, steps)

    def test_lattice_reprices_option_free_bond_exactly(self):
        for rng, bond, settlement in cases(150, seed=11):
            curve = random_curve(rng, settlement)
            lattice = Lattice(curve, settlement, bond.maturity, rng.uniform(0, 0.03), rng.randrange(2, 120))
            flows, _ = lattice_inputs(bond, settlement, curve)
            self.assertAlmostEqual(lattice.price(flows, [], 0.004, curve),
                                   curve_dirty(bond, settlement, curve, 0.004), places=8)

    def test_callable_never_above_straight_and_falls_with_volatility(self):
        straight = self.value(self.straight)
        values = [self.value(self.callable_bond, vol) for vol in (0.0, 0.005, 0.01, 0.02)]
        self.assertTrue(all(v <= straight + 1e-10 for v in values))
        self.assertEqual(values, sorted(values, reverse=True))

    def test_putable_never_below_straight_and_rises_with_volatility(self):
        straight = self.value(Bond(D(2024, 3, 15), D(2031, 3, 15), 0.05))
        values = [self.value(self.putable_bond, vol) for vol in (0.0, 0.005, 0.01, 0.02)]
        self.assertTrue(all(v >= straight - 1e-10 for v in values))
        self.assertEqual(values, sorted(values))

    def test_unreachable_call_price_is_worth_nothing(self):
        bond = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.09, calls=((D(2028, 3, 15), 900.0),))
        self.assertAlmostEqual(self.value(bond), self.value(self.straight), places=9)

    def test_zero_volatility_single_call_is_min_of_two_paths(self):
        when = D(2028, 3, 15)
        bond = Bond(D(2024, 3, 15), D(2031, 3, 15), 0.09, calls=((when, 100.0),))
        flows, exercises = lattice_inputs(bond, SETTLE, self.curve)
        df0 = self.curve.discount(SETTLE)
        to_maturity = curve_dirty(self.straight, SETTLE, self.curve)
        t_call, strike, _, _ = exercises[0]
        called = sum(a * self.curve.discount_t(t) for t, a in flows if t <= t_call)
        called = (called + strike * self.curve.discount_t(t_call)) / df0
        self.assertAlmostEqual(self.value(bond, 0.0), min(to_maturity, called), places=8)

    def test_coupon_rolled_past_call_date_is_not_called_away(self):
        # Regression: 15 Jul 2028 is a Saturday, paid Monday 17th; call is Sunday 16th.
        flat = Curve(AS_OF, (1.0, 10.0), (0.01, 0.01))
        bond = Bond(D(2026, 7, 15), D(2031, 7, 15), 0.12, business_day="following",
                    calls=((D(2028, 7, 16), 100.0),))
        pays = (D(2027, 1, 15), D(2027, 7, 15), D(2028, 1, 17), D(2028, 7, 17))
        expected = sum(6 * flat.discount(d) for d in pays)
        expected += (100 + 6 / 180) * flat.discount(D(2028, 7, 16))
        self.assertAlmostEqual(dirty_value(bond, SETTLE, flat, 0.0, 0.0),
                               expected / flat.discount(SETTLE), places=8)

    def test_step_count_convergence(self):
        self.assertAlmostEqual(self.value(self.callable_bond, steps=200),
                               self.value(self.callable_bond, steps=1600), delta=0.05)

    def test_oas_round_trip(self):
        dirty = self.value(self.callable_bond, spread=0.0123)
        clean = dirty - accrued_interest(self.callable_bond, SETTLE)
        self.assertAlmostEqual(implied_spread(self.callable_bond, SETTLE, self.curve, clean),
                               0.0123, places=8)


if __name__ == "__main__":
    unittest.main()
